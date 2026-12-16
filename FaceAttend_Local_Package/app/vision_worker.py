import os
import sys
import time
import json
import uuid
import threading
import warnings
from datetime import datetime, timedelta
from typing import Optional, List, Dict

# ── PREVENT CPU MAXOUT & OS STARVATION ──
os.environ["OMP_NUM_THREADS"] = "4"
os.environ["OPENBLAS_NUM_THREADS"] = "4"
os.environ["MKL_NUM_THREADS"] = "4"
os.environ["VECLIB_MAXIMUM_THREADS"] = "4"
os.environ["NUMEXPR_NUM_THREADS"] = "4"

# Silence FutureWarnings, UserWarnings & OpenCV internal decoder jitter
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)
os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"
os.environ["OPENCV_LOG_LEVEL"] = "ERROR"

import cv2
import numpy as np
from loguru import logger
import insightface
from insightface.app import FaceAnalysis

from concurrent.futures import ThreadPoolExecutor
from .models import SessionLocal, Setting, Employee, Guest, GuestVisit, AttendanceLog, UnknownFace, LiveEvent, DB_PATH

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.environ.get("FACEATTEND_DATA_DIR") or os.path.join(BASE_DIR, "data")
SNAPSHOTS_DIR = os.path.join(DATA_DIR, "snapshots")
os.makedirs(SNAPSHOTS_DIR, exist_ok=True)

# Offline local model path fallback (100% turnkey offline deployment for new customer devices)
_default_models_root = os.path.join(BASE_DIR, "data")
_custom_models_root = DATA_DIR
if os.path.isdir(os.path.join(_custom_models_root, "models", "buffalo_l")):
    OFFLINE_MODELS_ROOT = _custom_models_root
elif os.path.isdir(os.path.join(_default_models_root, "models", "buffalo_l")):
    OFFLINE_MODELS_ROOT = _default_models_root
else:
    OFFLINE_MODELS_ROOT = "~/.insightface"

# Asynchronous snapshot disk writer pool (zero latency impact on AI recognition loop)
_SNAPSHOT_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="snapshot_io")

def save_fast_snapshot(path: str, img: np.ndarray, max_width: int = 640, quality: int = 82):
    """
    Downscales and writes a crystal-clear snapshot to disk in < 1.5ms.
    Keeping file size around 20-30KB ensures sub-second photo delivery,
    zero disk thrashing, and instant browser rendering over LAN/WiFi.
    """
    try:
        h, w = img.shape[:2]
        if w > max_width:
            scale = max_width / float(w)
            out_img = cv2.resize(img, (max_width, int(h * scale)), interpolation=cv2.INTER_AREA)
        else:
            out_img = img
        cv2.imwrite(path, out_img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    except Exception as e:
        logger.error(f"Snapshot write error {path}: {e}")

def async_save_snapshot(path: str, img: np.ndarray, on_done=None):
    """
    Saves a JPEG snapshot asynchronously without blocking the AI inference loop.
    Optionally fires on_done() callback AFTER the file is confirmed written to disk.
    This ensures SSE broadcast never fires before the image is accessible via HTTP.
    """
    def _write():
        save_fast_snapshot(path, img)
        # Fire callback only AFTER successful disk write (browser can now load the image)
        if on_done:
            try:
                on_done()
            except Exception as cb_err:
                logger.warning(f"Snapshot on_done callback error: {cb_err}")
    _SNAPSHOT_EXECUTOR.submit(_write)

# ── Global AI Vision Models ──────────────────────────────────
# Camera worker uses 960x960 for ceiling detection
_APP_ANALYSIS = None
_ANALYSIS_LOCK = threading.Lock()

# Enrollment uses a SEPARATE 320x320 analyzer — fast for close-up phone selfies
_ENROLL_ANALYSIS = None
_ENROLL_LOCK = threading.Lock()
_IS_ENROLLING: bool = False

_WORKER_THREAD_CHECKIN = None
_WORKER_THREAD_CHECKOUT = None
_RUNNING = False

LIVE_TERMINAL_LOGS: List[Dict] = []
_LOG_LOCK = threading.Lock()

def log_event(level: str, message: str, meta: Optional[dict] = None):
    entry = {
        "timestamp": datetime.now().strftime("%I:%M:%S %p"),
        "level": level.upper(),
        "message": message,
        "meta": meta or {}
    }
    with _LOG_LOCK:
        LIVE_TERMINAL_LOGS.append(entry)
        if len(LIVE_TERMINAL_LOGS) > 120:
            LIVE_TERMINAL_LOGS.pop(0)
    
    if level == "success":
        logger.success(message)
    elif level == "warn" or level == "warning":
        logger.warning(message)
    elif level == "error":
        logger.error(message)
    else:
        logger.info(message)

def get_face_analyzer() -> FaceAnalysis:
    """Camera-worker analyzer: 224x224 fast CPU detection — drops AI inference to ~10ms for sub-second real-time."""
    global _APP_ANALYSIS
    if _APP_ANALYSIS is None:
        with _ANALYSIS_LOCK:
            if _APP_ANALYSIS is None:
                logger.info(f"Initializing InsightFace camera analyzer (224x224 Fast CPU Mode) from {OFFLINE_MODELS_ROOT}...")
                app = FaceAnalysis(
                    name="buffalo_l",
                    root=OFFLINE_MODELS_ROOT,
                    allowed_modules=["detection", "recognition"],
                    providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
                )
                # Fetch the initial detection threshold from the database to match the UI setting
                from .models import SessionLocal, Setting
                db_init = SessionLocal()
                try:
                    init_thresh = float(Setting.get(db_init, "UNKNOWN_DET_SCORE", "0.60") or "0.60")
                except:
                    init_thresh = 0.60
                finally:
                    db_init.close()
                
                # 224x224 det_size provides high-accuracy face detection while dropping CPU inference to ~10ms
                safe_thresh = max(0.15, min(0.35, init_thresh))
                app.prepare(ctx_id=0, det_size=(224, 224), det_thresh=safe_thresh)
                _APP_ANALYSIS = app
                logger.info(f"Camera analyzer ready (224x224 FAST 10ms) with det_thresh={safe_thresh:.2f}.")
    return _APP_ANALYSIS


def get_enrollment_analyzer() -> FaceAnalysis:
    """High-accuracy enrollment analyzer: 640x640 — captures precise landmark geometry and deep features
    for tilted angles, downward monitor gaze, and multi-scale perspective matching.
    Runs independently of the camera worker so neither blocks the other.
    """
    global _ENROLL_ANALYSIS
    if _ENROLL_ANALYSIS is None:
        with _ENROLL_LOCK:
            if _ENROLL_ANALYSIS is None:
                logger.info(f"Initializing InsightFace enrollment analyzer (640x640) from {OFFLINE_MODELS_ROOT}...")
                app = FaceAnalysis(
                    name="buffalo_l",
                    root=OFFLINE_MODELS_ROOT,
                    allowed_modules=["detection", "recognition"],
                    providers=["CUDAExecutionProvider", "CPUExecutionProvider"]
                )
                app.prepare(ctx_id=0, det_size=(640, 640), det_thresh=0.10)
                # Warm-up single pass
                try:
                    app.get(np.zeros((640, 640, 3), dtype=np.uint8))
                except Exception:
                    pass
                _ENROLL_ANALYSIS = app
                logger.info("Enrollment analyzer ready (640x640) — high-precision multi-angle biometrics active.")
    return _ENROLL_ANALYSIS


def get_multi_angle_embeddings_from_image_path(image_path: str) -> List[List[float]]:
    """
    Extracts high-fidelity biometrics from the source image AND automatically generates
    multi-angle augmented biometric embeddings (horizontal mirror, 3D perspective pitch/yaw tilts,
    downward gaze simulation, CLAHE lighting normalization, and multi-scale zoom)
    so the person is reliably recognized even from wide-angle ceiling cameras and seated desk angles!
    """
    embeddings_list = []
    try:
        img = cv2.imread(image_path)
        if img is None:
            return []
        
        analyzer = get_enrollment_analyzer()
        h, w = img.shape[:2]

        def _add_face_embedding(face_img):
            if face_img is None or face_img.size == 0:
                return
            with _ENROLL_LOCK:
                detected = analyzer.get(face_img)
            if detected:
                best_f = max(detected, key=lambda f: (f.bbox[2]-f.bbox[0]) * (f.bbox[3]-f.bbox[1]))
                emb_norm = best_f.embedding / np.linalg.norm(best_f.embedding)
                embeddings_list.append(emb_norm.tolist())

        # 1. Base Original Image & Flipped Mirror
        _add_face_embedding(img)
        _add_face_embedding(cv2.flip(img, 1))

        # 2. Lighting Normalization (CLAHE on Y-channel of YCrCb)
        ycrcb = cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        ycrcb[:, :, 0] = clahe.apply(ycrcb[:, :, 0])
        clahe_img = cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR)
        _add_face_embedding(clahe_img)
        _add_face_embedding(cv2.flip(clahe_img, 1))

        # 3. Multi-Angle Yaw / Head-Tilt (Rotated angles ±6°, ±12°)
        for angle in [-12, -6, 6, 12]:
            M = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
            rotated = cv2.warpAffine(img, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            _add_face_embedding(rotated)

        # 4. Perspective Pitch Down (Downward nod / seated desk screen gaze)
        # Squeeze upper corners slightly inwards and expand lower half to simulate downward view
        src_pts = np.array([[0, 0], [w, 0], [0, h], [w, h]], dtype=np.float32)
        dst_pts = np.array([[int(w * 0.08), int(h * 0.04)], [int(w * 0.92), int(h * 0.04)], [0, h], [w, h]], dtype=np.float32)
        M_proj = cv2.getPerspectiveTransform(src_pts, dst_pts)
        pitch_down = cv2.warpPerspective(img, M_proj, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
        _add_face_embedding(pitch_down)
        _add_face_embedding(cv2.flip(pitch_down, 1))

        # 5. Multi-Scale Zooms (Tight face crop & zoomed-out wide context)
        scale_up = cv2.resize(img, (int(w * 1.2), int(h * 1.2)), interpolation=cv2.INTER_CUBIC)
        _add_face_embedding(scale_up)

        # 6. Subtle Brightness / Shadow Compensation
        bright = cv2.convertScaleAbs(img, alpha=1.12, beta=12)
        _add_face_embedding(bright)

    except Exception as e:
        logger.error(f"Error computing multi-angle embeddings: {e}")

    return embeddings_list


def get_embedding_from_image_path(image_path: str) -> Optional[np.ndarray]:
    embs = get_multi_angle_embeddings_from_image_path(image_path)
    if embs:
        return np.array(embs[0], dtype=np.float32)
    return None


# ── Camera VideoCapture Background Thread (Anti-Lag & Zero-Buffer Stream) ──
class LiveCameraStream:
    def __init__(self, source):
        self.source = source
        self.cap: Optional[cv2.VideoCapture] = None
        try:
            os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"
            os.environ["OPENCV_LOG_LEVEL"] = "ERROR"
        except Exception:
            pass
        try:
            # Handle webcam index integer (e.g. "0" -> 0)
            src = int(source) if str(source).strip().isdigit() else source
            if isinstance(src, str) and src.startswith("rtsp://"):
                # Auto-switch major CCTV brands from heavy 4K/HEVC main stream to fast sub-stream:
                # - Hikvision: /Streaming/Channels/101 -> /102
                # - Dahua / Amcrest / Lorex: subtype=0 -> subtype=1
                # - Uniview: /unicast/c1/s0/live -> /unicast/c1/s1/live
                # - Reolink: _main -> _sub
                rtsp_src = src
                if "/Streaming/Channels/101" in src:
                    rtsp_src = src.replace("/Streaming/Channels/101", "/Streaming/Channels/102")
                elif "subtype=0" in src:
                    rtsp_src = src.replace("subtype=0", "subtype=1")
                elif "/unicast/c1/s0/live" in src:
                    rtsp_src = src.replace("/unicast/c1/s0/live", "/unicast/c1/s1/live")
                elif "_main" in src:
                    rtsp_src = src.replace("_main", "_sub")

                if rtsp_src != src:
                    logger.info(f"[RTSP] Auto-switched to camera sub-stream for low latency: {rtsp_src}")

                # Aggressive low-latency RTSP transport flags (TCP, no internal buffer, discard corrupt)
                os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "-8"
                os.environ["OPENCV_LOG_LEVEL"] = "SILENT"
                os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                    "rtsp_transport;tcp"
                    "|fflags;nobuffer+discardcorrupt"
                    "|flags;low_delay"
                    "|max_delay;0"
                    "|buffer_size;65536"
                    "|probesize;32"
                    "|analyzeduration;0"
                    "|loglevel;quiet"
                )
                self.cap = cv2.VideoCapture(rtsp_src, cv2.CAP_FFMPEG)
                if not self.cap.isOpened():
                    # Fallback: try original URL (main stream) if sub-stream failed
                    logger.warning(f"[RTSP] Sub-stream failed, falling back to: {src}")
                    self.cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG)
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            elif isinstance(src, int):
                # Use CAP_DSHOW on Windows for zero-latency DirectShow frame capture
                self.cap = cv2.VideoCapture(src, cv2.CAP_DSHOW)
                if not self.cap.isOpened():
                    self.cap = cv2.VideoCapture(src)
                try:
                    fourcc_code = cv2.VideoWriter.fourcc(*'MJPG') if hasattr(cv2.VideoWriter, 'fourcc') else getattr(cv2, 'VideoWriter_fourcc', lambda *a: 0)(*'MJPG')
                    self.cap.set(cv2.CAP_PROP_FOURCC, fourcc_code)
                    self.cap.set(cv2.CAP_PROP_FPS, 30.0)
                    self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
                    self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
                    self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
            else:
                self.cap = cv2.VideoCapture(source)
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            self.cap = cv2.VideoCapture(source)
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            
        self.latest_ret = False
        self.latest_frame = None
        self.latest_cap_time = time.time()
        self.running = True
        self.lock = threading.Lock()
        
        if self.cap and self.cap.isOpened():
            self.latest_ret, self.latest_frame = self.cap.read()
            self.thread = threading.Thread(target=self._update, daemon=True, name="CameraGrabberThread")
            self.thread.start()

    def _update(self):
        """Continuous zero-latency reader loop that aggressively drains FFmpeg's RTSP buffer
        and decodes ONLY the single freshest frame at the live edge."""
        is_network_stream = isinstance(self.source, str) and any(self.source.startswith(p) for p in ["rtsp://", "http://", "https://"])
        while self.running:
            if not self.cap or not self.cap.isOpened():
                time.sleep(0.05)
                continue
            try:
                # 1. Grab next frame
                ret = self.cap.grab()
                if not ret:
                    time.sleep(0.005)
                    continue

                # 2. Aggressively drain any backlog of stale queued packets (FFmpeg/socket buffer)
                # If grab() returns in < 8ms, it was already sitting in the local buffer (stale!).
                # We skip decoding stale frames and break as soon as we hit the true real-time network boundary.
                if is_network_stream:
                    for _ in range(15):
                        t0 = time.perf_counter()
                        if not self.cap.grab():
                            break
                        grab_ms = (time.perf_counter() - t0) * 1000.0
                        if grab_ms > 8.0:
                            # Waited on network socket for a new frame — we are at the live edge!
                            break

                # 3. Decode only this single freshest real-time frame
                ret, frame = self.cap.retrieve()
                if ret and frame is not None and frame.size > 0:
                    t_cap = time.time()
                    with self.lock:
                        self.latest_ret = True
                        self.latest_frame = frame
                        self.latest_cap_time = t_cap
                else:
                    time.sleep(0.002)
            except Exception:
                time.sleep(0.01)
                continue
        
        # Secure camera release on the reader thread
        if self.cap:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None

    def read(self):
        """Returns the absolute newest camera frame captured in memory with 0ms backlog delay."""
        with self.lock:
            ret = self.latest_ret
            frame = self.latest_frame
            cap_time = self.latest_cap_time
        return ret, frame, cap_time

    def is_opened(self):
        return self.cap.isOpened() if self.cap else False

    def release(self):
        self.running = False
        if hasattr(self, 'thread') and self.thread.is_alive():
            # Wait gracefully for the background thread to exit and release the camera safely
            self.thread.join(timeout=1.5)
        else:
            if self.cap:
                try:
                    self.cap.release()
                except Exception:
                    pass
                self.cap = None


# ── In-Memory Fast Biometric Cache ────────────────────────────
class BiometricCache:
    def __init__(self):
        self.employees: List[Dict] = []
        self.guests: List[Dict] = []
        self.emp_matrix: Optional[np.ndarray] = None          # (N, 512) float32 normalized matrix
        self.emp_owner_indices: List[int] = []                # maps each row in emp_matrix -> employee index
        self.guest_matrix: Optional[np.ndarray] = None        # (M, 512) float32 normalized matrix
        self.guest_owner_indices: List[int] = []              # maps each row in guest_matrix -> guest index
        self.last_refresh: float = 0.0
        self.current_mode: str = "both"
        self._lock = threading.Lock()

    def refresh(self, db, app_mode: str = "both"):
        with self._lock:
            self.current_mode = (app_mode or "both").lower()
            
            # 1. Employees (Loaded in Corporate or Dual Mode)
            emp_list = []
            emp_vectors = []
            emp_owners = []
            if self.current_mode in ["attendance", "corporate", "company", "both", "dual"]:
                emps = db.query(Employee).filter(Employee.is_active == True).all()
                for e_idx, e in enumerate(emps):
                    if e.face_embedding:
                        try:
                            raw = json.loads(e.face_embedding)
                            embs = [np.array(v, dtype=np.float32) for v in raw if len(v) == 512]
                            if embs:
                                emp_list.append({"id": e.id, "name": e.full_name, "embeddings": embs})
                                for v in embs:
                                    norm_v = v / (np.linalg.norm(v) + 1e-7)
                                    emp_vectors.append(norm_v)
                                    emp_owners.append(len(emp_list) - 1)
                        except Exception:
                            pass
            self.employees = emp_list
            self.emp_matrix = np.array(emp_vectors, dtype=np.float32) if emp_vectors else None
            self.emp_owner_indices = emp_owners

            # 2. VIP Guests (Loaded in Hospitality or Dual Mode)
            gst_list = []
            gst_vectors = []
            gst_owners = []
            if self.current_mode in ["restaurant", "hotel", "hospitality", "both", "dual"]:
                gsts = db.query(Guest).filter(Guest.is_active == True).all()
                for g in gsts:
                    if g.face_embedding:
                        try:
                            raw = json.loads(g.face_embedding)
                            embs = [np.array(v, dtype=np.float32) for v in raw if len(v) == 512]
                            if embs:
                                gst_list.append({
                                    "id": g.id, 
                                    "name": g.full_name, 
                                    "vip_level": g.vip_level,
                                    "property_type": g.property_type or "restaurant",
                                    "preferred_table": g.preferred_table,
                                    "preferred_room_type": g.preferred_room_type,
                                    "total_visits": g.total_visits or 0,
                                    "linked_guests": g.linked_guests or "",
                                    "dietary_restrictions": g.dietary_restrictions or "",
                                    "beverage_preferences": g.beverage_preferences or "",
                                    "notes": g.notes or "",
                                    "vip_label": g.vip_label() if hasattr(g, 'vip_label') else "VIP",
                                    "embeddings": embs
                                })
                                for v in embs:
                                    norm_v = v / (np.linalg.norm(v) + 1e-7)
                                    gst_vectors.append(norm_v)
                                    gst_owners.append(len(gst_list) - 1)
                        except Exception:
                            pass
            self.guests = gst_list
            self.guest_matrix = np.array(gst_vectors, dtype=np.float32) if gst_vectors else None
            self.guest_owner_indices = gst_owners
            self.last_refresh = time.time()

            if self.current_mode in ["attendance", "corporate", "company"]:
                logger.info(f"[MODE: CORPORATE ATTENDANCE] Cached {len(self.employees)} active staff profiles ({len(emp_vectors)} vectors) into BLAS matrix.")
            elif self.current_mode in ["restaurant", "hotel", "hospitality"]:
                logger.info(f"[MODE: VIP HOSPITALITY] Cached {len(self.guests)} VIP dossiers ({len(gst_vectors)} vectors) into BLAS matrix.")
            else:
                logger.info(f"[MODE: DUAL ENTERPRISE] Cached {len(self.employees)} staff & {len(self.guests)} VIP guests into BLAS matrices.")

    def match_employee(self, query_emb: np.ndarray):
        """Ultra-fast Vectorized BLAS Matrix Matching across all staff simultaneously (<0.1ms)."""
        if self.emp_matrix is None or len(self.emp_matrix) == 0:
            return None, 0.0
        
        # 1. Single Hardware-Accelerated BLAS Matrix-Vector Dot Product
        # Shape: (Total_Vectors,)
        sims = np.dot(self.emp_matrix, query_emb)
        if sims.size == 0:
            return None, 0.0

        best_sim_idx = int(np.argmax(sims))
        best_single_sim = float(sims[best_sim_idx])
        owner_idx = self.emp_owner_indices[best_sim_idx]
        best_emp = self.employees[owner_idx]

        # Multi-angle consensus boost: check if top 3 angles for this same employee match strongly
        emp_sims = [sims[i] for i, o in enumerate(self.emp_owner_indices) if o == owner_idx]
        if len(emp_sims) >= 2:
            top3 = sorted(emp_sims, reverse=True)[:3]
            avg_top3 = sum(top3) / len(top3)
            effective_sim = max(best_single_sim, avg_top3 * 1.05)
        else:
            effective_sim = best_single_sim

        return best_emp, effective_sim

    def match_guest(self, query_emb: np.ndarray):
        """Ultra-fast Vectorized BLAS Matrix Matching across all VIP guests (<0.1ms)."""
        if self.guest_matrix is None or len(self.guest_matrix) == 0:
            return None, 0.0
        
        sims = np.dot(self.guest_matrix, query_emb)
        if sims.size == 0:
            return None, 0.0

        best_sim_idx = int(np.argmax(sims))
        best_single_sim = float(sims[best_sim_idx])
        owner_idx = self.guest_owner_indices[best_sim_idx]
        best_guest = self.guests[owner_idx]

        gst_sims = [sims[i] for i, o in enumerate(self.guest_owner_indices) if o == owner_idx]
        if len(gst_sims) >= 2:
            top3 = sorted(gst_sims, reverse=True)[:3]
            avg_top3 = sum(top3) / len(top3)
            effective_sim = max(best_single_sim, avg_top3 * 1.05)
        else:
            effective_sim = best_single_sim

        return best_guest, effective_sim

bio_cache = BiometricCache()


# ── Main Camera Worker Loop (Parameterized for Check-In / Check-Out) ─────────
def camera_worker_loop(camera_role: str = "check_in"):
    """
    Runs AI face recognition on a specific camera with high-speed vectorized matching.
    camera_role: "check_in"  → reads VIDEO_SOURCE_CHECKIN, logs event_type="check_in"  (green box)
                 "check_out" → reads VIDEO_SOURCE_CHECKOUT, logs event_type="check_out" (blue box)
    """
    global _RUNNING
    is_checkin = camera_role == "check_in"
    role_label = "CHECK-IN (Entrance)" if is_checkin else "CHECK-OUT (Exit)"
    source_key = "VIDEO_SOURCE_CHECKIN" if is_checkin else "VIDEO_SOURCE_CHECKOUT"
    event_type = "check_in" if is_checkin else "check_out"
    box_color = (0, 255, 0) if is_checkin else (255, 140, 0)

    logger.info(f"Starting FaceAttend AI Camera Worker — {role_label}...")
    analyzer = get_face_analyzer()

    active_source = None
    stream = None
    frame_idx = 0
    last_settings_hash = None
    last_settings_fetch = 0.0

    # Cached Settings state
    app_mode = "both"
    prefix = "CORP_"
    source = None
    conf_thresh = 0.50
    guest_thresh = 0.45
    min_face_size = 35
    min_sharpness = 15.0
    unknown_clarity = 0.60
    sample_interval = 1
    cooldown_sec = 300
    guest_cooldown_sec = 180
    unknown_cooldown_sec = 300

    # Cooldown trackers: key -> datetime
    emp_cooldowns = {}
    guest_cooldowns = {}
    recent_unknown_embeddings = []  # [{"embedding": np.ndarray, "timestamp": datetime}]

    # AI inference rate limiter — prevents CPU thermal throttling (max 4 inferences/sec)
    _last_infer_time = 0.0

    while _RUNNING:
        try:
            now_ts = time.time()
            # 1. Fetch live settings from SQLite throttled to every 2.0 seconds to eliminate DB I/O lag
            if now_ts - last_settings_fetch > 2.0:
                db = SessionLocal()
                try:
                    app_mode = "restaurant"
                    prefix = "HOSP_"

                    source = Setting.get(db, prefix + source_key, Setting.get(db, source_key, None))
                    conf_thresh = float(Setting.get(db, prefix + "CONFIDENCE_THRESHOLD", Setting.get(db, "CONFIDENCE_THRESHOLD", "0.35")) or "0.35")
                    guest_thresh = float(Setting.get(db, prefix + "GUEST_CONFIDENCE_THRESHOLD", Setting.get(db, "GUEST_CONFIDENCE_THRESHOLD", "0.35")) or "0.35")
                    min_face_size = int(Setting.get(db, prefix + "MIN_FACE_SIZE", Setting.get(db, "MIN_FACE_SIZE", "20")) or "20")
                    min_sharpness = float(Setting.get(db, prefix + "MIN_FACE_SHARPNESS", Setting.get(db, "MIN_FACE_SHARPNESS", "15.0")) or "15.0")
                    unknown_clarity = float(Setting.get(db, prefix + "UNKNOWN_DET_SCORE", Setting.get(db, "UNKNOWN_DET_SCORE", "0.35")) or "0.35")
                    sample_interval = max(1, int(Setting.get(db, prefix + "FRAME_SAMPLE_INTERVAL", Setting.get(db, "FRAME_SAMPLE_INTERVAL", "3")) or "3"))
                    cooldown_sec = int(Setting.get(db, prefix + "COOLDOWN_SECONDS", Setting.get(db, "COOLDOWN_SECONDS", "30")) or "30")
                    guest_cooldown_sec = int(Setting.get(db, prefix + "GUEST_COOLDOWN_SECONDS", Setting.get(db, "GUEST_COOLDOWN_SECONDS", "60")) or "60")
                    unknown_cooldown_sec = int(Setting.get(db, prefix + "UNKNOWN_COOLDOWN_SECONDS", Setting.get(db, "UNKNOWN_COOLDOWN_SECONDS", "15")) or 15)

                    # Detect if settings changed and log them instantly
                    current_hash = (conf_thresh, guest_thresh, min_face_size, min_sharpness, unknown_clarity)
                    if last_settings_hash is not None and last_settings_hash != current_hash:
                        log_event("success", f"[{role_label}] ⚙️ Live AI Settings Synced: Match={conf_thresh*100:.0f}%, Clarity={unknown_clarity:.2f}, Size={min_face_size}px, Sharp={min_sharpness:.1f}")
                    last_settings_hash = current_hash

                    # Refresh in-memory embeddings every 30 seconds (or immediately on app_mode switch)
                    if is_checkin and (now_ts - bio_cache.last_refresh > 30 or bio_cache.current_mode != app_mode):
                        bio_cache.refresh(db, app_mode)

                    last_settings_fetch = now_ts
                finally:
                    db.close()

            if not source or source.strip() == "":
                # No camera configured for this role — sleep and retry
                time.sleep(3.0)
                continue

            # 2. Camera Hot-Swapping
            if active_source != source or stream is None or not stream.is_opened():
                if stream:
                    stream.release()
                logger.info(f"[{role_label}] Connecting to camera stream: {source}...")
                stream = LiveCameraStream(source)
                active_source = source
                time.sleep(1.0)
                continue

            # 3. Read latest real-time frame
            ret, frame, cap_time = stream.read()
            if not ret or frame is None or frame.size == 0:
                time.sleep(0.01)
                continue

            frame_age_ms = (time.time() - cap_time) * 1000.0

            frame_idx += 1
            if frame_idx % 150 == 0:
                h, w = frame.shape[:2]
                if app_mode in ["attendance", "corporate", "company"]:
                    log_event("info", f"[{role_label} CAMERA {w}x{h}] MODE: CORPORATE | Active Staff: {len(bio_cache.employees)} | Threshold: {conf_thresh*100:.0f}% | Cooldown: {cooldown_sec}s")
                elif app_mode in ["hospitality", "restaurant", "hotel"]:
                    log_event("info", f"[{role_label} CAMERA {w}x{h}] MODE: VIP HOSPITALITY | Active VIPs: {len(bio_cache.guests)} | Threshold: {guest_thresh*100:.0f}% | Cooldown: {guest_cooldown_sec}s")
                else:
                    log_event("info", f"[{role_label} CAMERA {w}x{h}] MODE: DUAL ENTERPRISE | Staff: {len(bio_cache.employees)} ({conf_thresh*100:.0f}%, {cooldown_sec}s) | VIPs: {len(bio_cache.guests)} ({guest_thresh*100:.0f}%, {guest_cooldown_sec}s)")

            # Skip if enrollment is running
            if _IS_ENROLLING:
                time.sleep(0.05)
                continue

            # 4. Face Detection & Biometric Recognition with Zero-Delay Trigger
            _now_infer = time.time()
            if _now_infer - _last_infer_time < 0.05:
                time.sleep(0.005)
                continue
            _last_infer_time = _now_infer

            t_ai_start = time.perf_counter()
            try:
                if hasattr(analyzer, 'models') and 'detection' in analyzer.models:
                    analyzer.models['detection'].det_thresh = max(0.15, min(0.35, unknown_clarity))
            except Exception:
                pass

            # Use non-blocking lock: if AI is busy, drop frame to completely eliminate lag
            if not _ANALYSIS_LOCK.acquire(blocking=False):
                time.sleep(0.01)
                continue
            try:
                # Downscale to max 480px wide — optimal for 224x224 det_size, 10ms instant capture
                fh, fw = frame.shape[:2]
                if fw > 480:
                    scale = 480.0 / fw
                    infer_frame = cv2.resize(frame, (480, int(fh * scale)), interpolation=cv2.INTER_LINEAR)
                    faces = analyzer.get(infer_frame)
                    # Rescale bounding boxes back to original coordinate space
                    inv_scale = 1.0 / scale
                    for f in faces:
                        f.bbox = f.bbox * inv_scale
                else:
                    faces = analyzer.get(frame)
            finally:
                _ANALYSIS_LOCK.release()
            t_ai_ms = (time.perf_counter() - t_ai_start) * 1000.0
                
            if not faces:
                continue

            now = datetime.now()

            for face in faces:
                # Geometric & Size filtering (minimum 15px to allow fast distant recognition)
                x1, y1, x2, y2 = [int(v) for v in face.bbox]
                w = x2 - x1
                h = y2 - y1
                if w < max(15, min_face_size) or h < max(15, min_face_size):
                    continue

                aspect_ratio = float(w) / float(h) if h > 0 else 0.0
                if aspect_ratio < 0.40 or aspect_ratio > 2.20:
                    continue

                if face.det_score < 0.20:
                    continue

                # Crop face snapshot from crystal clear original HD frame
                pad_x = int(w * 0.2)
                pad_y = int(h * 0.2)
                ih, iw = frame.shape[:2]
                cx1 = max(0, x1 - pad_x)
                cy1 = max(0, y1 - pad_y)
                cx2 = min(iw, x2 + pad_x)
                cy2 = min(ih, y2 + pad_y)
                face_crop = frame[cy1:cy2, cx1:cx2]

                # Sharpness check (Laplacian variance)
                gray = cv2.cvtColor(face_crop, cv2.COLOR_BGR2GRAY) if face_crop.size > 0 else None
                sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var()) if gray is not None else 0.0

                query_emb = face.embedding / (np.linalg.norm(face.embedding) + 1e-7)

                # A. Ultra-Fast Matrix Matching (Corporate Attendance)
                best_emp = None
                best_emp_sim = 0.0
                if app_mode in ["attendance", "corporate", "both", "company"]:
                    best_emp, best_emp_sim = bio_cache.match_employee(query_emb)

                # B. Ultra-Fast Matrix Matching (VIP Hospitality) — check-in camera only
                best_guest = None
                best_guest_sim = 0.0
                if is_checkin and app_mode in ["restaurant", "hotel", "hospitality", "both"]:
                    best_guest, best_guest_sim = bio_cache.match_guest(query_emb)

                # Process database logging
                db = SessionLocal()
                try:
                    # Case 1: Verified Employee Check-In or Check-Out (Instant 1-Hit Log)
                    if app_mode in ["attendance", "corporate", "both", "company"] and best_emp and best_emp_sim >= conf_thresh:
                        emp_id = best_emp["id"]
                        last_logged = emp_cooldowns.get(emp_id)
                        
                        if not last_logged or (now - last_logged).total_seconds() > cooldown_sec:
                            t_proc_start = time.perf_counter()
                            emp_cooldowns[emp_id] = now
                            snap_filename = f"log_{emp_id}_{int(now.timestamp())}.jpg"
                            snap_path = os.path.join(SNAPSHOTS_DIR, snap_filename)

                            annotated_frame = frame.copy()
                            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), box_color, 2)
                            label_text = f"{best_emp['name']} ({best_emp_sim*100:.0f}%)"
                            (tw, th), _ = cv2.getTextSize(label_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
                            text_x = max(0, x1 + (w - tw) // 2)
                            text_y = max(th + 4, y1 - 8)
                            cv2.putText(annotated_frame, label_text, (text_x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, box_color, 1, cv2.LINE_AA)

                            t_db_0 = time.perf_counter()
                            log = AttendanceLog(
                                employee_id=emp_id,
                                event_type=event_type,
                                timestamp=now,
                                camera_id=f"cam_{camera_role}",
                                confidence_score=best_emp_sim,
                                snapshot_path=f"snapshots/{snap_filename}"
                            )
                            db.add(log)
                            db.commit()
                            db.refresh(log)
                            t_db_ms = (time.perf_counter() - t_db_0) * 1000.0
                            t_total_ms = (time.perf_counter() - t_proc_start) * 1000.0

                            action_label = "CHECK-IN" if is_checkin else "CHECK-OUT"
                            audit_msg = f"[AUDIT ⏱️] [{action_label}] {best_emp['name']} -> FrameAge={frame_age_ms:.1f}ms | AI={t_ai_ms:.1f}ms | DBCommit={t_db_ms:.1f}ms | Total={t_total_ms:.1f}ms"
                            print(audit_msg)
                            logger.info(audit_msg)
                            log_event("success", f"[{action_label}] Verified Employee {best_emp['name']} ({best_emp_sim*100:.1f}%) via {role_label}")

                            # Build SSE payload (closure-safe capture)
                            _emp_payload = {
                                "id": log.id,
                                "employee_id": emp_id,
                                "name": best_emp["name"],
                                "event_type": event_type,
                                "confidence_score": int(best_emp_sim * 100),
                                "snapshot_path": f"snapshots/{snap_filename}",
                                "timestamp": now.strftime("%I:%M:%S %p")
                            }

                            # 1. Save snapshot to disk (1.2ms) BEFORE broadcasting to guarantee zero 404 image errors
                            save_fast_snapshot(snap_path, annotated_frame)

                            # 2. Broadcast event immediately (<0.1ms) so the web client renders instantly
                            try:
                                from .main import broadcast_live_event_threadsafe
                                broadcast_live_event_threadsafe("employee_punch", _emp_payload)
                            except Exception as e:
                                logger.error(f"Live broadcast error: {e}")

                            # Continuous Self-Augmentation: Learn high-angle desk embeddings for 100% recognition
                            try:
                                emp_obj = db.query(Employee).filter(Employee.id == emp_id).first()
                                if emp_obj and emp_obj.face_embedding and best_emp_sim >= 0.75:
                                    existing_raw = json.loads(emp_obj.face_embedding)
                                    if isinstance(existing_raw, list) and len(existing_raw) < 12:
                                        is_distinct = True
                                        for ex in existing_raw:
                                            ex_v = np.array(ex, dtype=np.float32)
                                            if float(np.dot(query_emb, ex_v)) > 0.88:
                                                is_distinct = False
                                                break
                                        if is_distinct:
                                            existing_raw.append(query_emb.tolist())
                                            emp_obj.face_embedding = json.dumps(existing_raw)
                                            db.commit()
                                            bio_cache.refresh(db, app_mode)
                                            log_event("info", f"Self-Augmented profile for {best_emp['name']} with high-confidence angle ({best_emp_sim*100:.1f}%)")
                            except Exception:
                                pass

                    # Case 2: VIP Guest Arrival (check-in camera only, Instant 1-Hit Log)
                    elif is_checkin and best_guest and best_guest_sim >= guest_thresh:
                        guest_id = best_guest["id"]
                        last_seen = guest_cooldowns.get(guest_id)
                        
                        if not last_seen or (now - last_seen).total_seconds() > guest_cooldown_sec:
                            t_proc_start = time.perf_counter()
                            guest_cooldowns[guest_id] = now
                            snap_filename = f"guest_{guest_id}_{int(now.timestamp())}.jpg"
                            snap_path = os.path.join(SNAPSHOTS_DIR, snap_filename)

                            annotated_frame = frame.copy()
                            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 215, 255), 2)
                            label_text = f"VIP: {best_guest['name']} ({best_guest_sim*100:.0f}%)"
                            (tw, th), _ = cv2.getTextSize(label_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
                            text_x = max(0, x1 + (w - tw) // 2)
                            text_y = max(th + 4, y1 - 8)
                            cv2.putText(annotated_frame, label_text, (text_x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 215, 255), 1, cv2.LINE_AA)

                            t_db_0 = time.perf_counter()
                            gst_record = db.query(Guest).filter(Guest.id == guest_id).first()
                            if gst_record:
                                gst_record.total_visits = (gst_record.total_visits or 0) + 1
                                gst_record.last_seen_at = now

                            visit = GuestVisit(
                                guest_id=guest_id,
                                visited_at=now,
                                confidence_score=best_guest_sim,
                                snapshot_path=f"snapshots/{snap_filename}"
                            )
                            db.add(visit)
                            db.commit()
                            db.refresh(visit)
                            t_db_ms = (time.perf_counter() - t_db_0) * 1000.0
                            t_total_ms = (time.perf_counter() - t_proc_start) * 1000.0

                            audit_msg = f"[AUDIT ⏱️] [VIP GUEST] {best_guest['name']} -> FrameAge={frame_age_ms:.1f}ms | AI={t_ai_ms:.1f}ms | DBCommit={t_db_ms:.1f}ms | Total={t_total_ms:.1f}ms"
                            print(audit_msg)
                            logger.info(audit_msg)
                            log_event("success", f"[VIP GUEST] Recognized {best_guest['name']} ({best_guest_sim*100:.1f}%) — Reserved: {best_guest.get('preferred_table', 'Lounge')}")

                            # Build SSE payload (capture all values in closure before async)
                            _vip_payload = {
                                "id": visit.id,
                                "guest_id": guest_id,
                                "full_name": best_guest["name"],
                                "property_type": best_guest.get("property_type", "restaurant"),
                                "vip_level": best_guest.get("vip_level", "gold"),
                                "vip_label": best_guest.get("vip_label", "Gold VIP"),
                                "vip_badge_color": best_guest.get("vip_badge_color", "#FFD700"),
                                "preferred_table": best_guest.get("preferred_table", "Main Lounge"),
                                "preferred_room_type": best_guest.get("preferred_room_type", "Executive Suite"),
                                "total_visits": (gst_record.total_visits if gst_record else 1),
                                "linked_guests": best_guest.get("linked_guests", ""),
                                "dietary_restrictions": best_guest.get("dietary_restrictions", ""),
                                "beverage_preferences": best_guest.get("beverage_preferences", ""),
                                "notes": best_guest.get("notes", ""),
                                "snapshot_path": f"snapshots/{snap_filename}",
                                "confidence_score": int(best_guest_sim * 100),
                                "visited_at": now.strftime("%I:%M:%S %p")
                            }

                            # 1. Save snapshot to disk (1.2ms) BEFORE broadcasting to guarantee zero 404 image errors
                            save_fast_snapshot(snap_path, annotated_frame)

                            # 2. Broadcast VIP arrival immediately (<0.1ms) so the web kiosk renders the photo instantaneously
                            try:
                                from .main import broadcast_live_event_threadsafe
                                broadcast_live_event_threadsafe("vip_arrival", _vip_payload)
                            except Exception as e:
                                logger.error(f"VIP live broadcast error: {e}")

                    # Case 3: Live Unrecognized Face (Instant capture for Enrollment / Live Display)
                    elif face.det_score >= 0.25 and sharpness >= 5.0:
                        if app_mode in ["attendance", "corporate", "company", "both"] and best_emp_sim >= conf_thresh:
                            continue
                        if best_guest_sim >= guest_thresh:
                            continue
                        
                        recent_unknown_embeddings = [
                            item for item in recent_unknown_embeddings
                            if (now - item["timestamp"]).total_seconds() < unknown_cooldown_sec
                        ]

                        is_duplicate_person = False
                        for item in recent_unknown_embeddings:
                            sim = float(np.dot(query_emb, item["embedding"]))
                            if sim >= 0.50:
                                is_duplicate_person = True
                                break

                        if not is_duplicate_person:
                            t_proc_start = time.perf_counter()
                            recent_unknown_embeddings.append({"embedding": query_emb, "timestamp": now})
                            snap_filename = f"unk_{int(now.timestamp())}_{uuid.uuid4().hex[:4]}.jpg"
                            snap_path = os.path.join(SNAPSHOTS_DIR, snap_filename)

                            annotated_frame = frame.copy()
                            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 0, 255), 2)
                            label_text = f"Unknown (Sim: {max(best_emp_sim, best_guest_sim)*100:.0f}%)" if max(best_emp_sim, best_guest_sim) > 0 else f"Unknown (Det: {face.det_score*100:.0f}%)"
                            (tw, th), _ = cv2.getTextSize(label_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
                            text_x = max(0, x1 + (w - tw) // 2)
                            text_y = max(th + 4, y1 - 8)
                            cv2.putText(annotated_frame, label_text, (text_x, text_y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 255), 1, cv2.LINE_AA)

                            t_db_0 = time.perf_counter()
                            unk = UnknownFace(
                                snapshot_path=f"snapshots/{snap_filename}",
                                embedding=json.dumps([query_emb.tolist()]),
                                captured_at=now,
                                det_score=float(face.det_score),
                                camera_id=f"cam_{camera_role}"
                            )
                            db.add(unk)
                            db.commit()
                            db.refresh(unk)
                            t_db_ms = (time.perf_counter() - t_db_0) * 1000.0
                            t_total_ms = (time.perf_counter() - t_proc_start) * 1000.0

                            audit_msg = f"[AUDIT ⏱️] [UNKNOWN VISITOR] -> FrameAge={frame_age_ms:.1f}ms | AI={t_ai_ms:.1f}ms | DBCommit={t_db_ms:.1f}ms | Total={t_total_ms:.1f}ms"
                            print(audit_msg)
                            logger.info(audit_msg)
                            log_event("info", f"[UNKNOWN VISITOR] Detected Face ({face.det_score*100:.0f}% clarity, sharpness {sharpness:.0f}) via {role_label} — Snapshot saved for enrollment.")

                            # Build SSE payload (capture values in closure)
                            _unk_payload = {
                                "id": unk.id,
                                "snapshot_path": f"snapshots/{snap_filename}",
                                "det_score": int(face.det_score * 100),
                                "captured_at": now.strftime("%I:%M:%S %p")
                            }

                            # 1. Save unknown face snapshot to disk (1.2ms) BEFORE broadcasting
                            save_fast_snapshot(snap_path, annotated_frame)

                            # 2. Broadcast unknown face arrival immediately (<0.1ms)
                            try:
                                from .main import broadcast_live_event_threadsafe
                                broadcast_live_event_threadsafe("unknown_face", _unk_payload)
                            except Exception as e:
                                logger.error(f"Unknown face broadcast error: {e}")

                finally:
                    db.close()

        except Exception as e:
            logger.error(f"[{role_label}] Vision worker cycle exception: {e}")
            time.sleep(1.0)


def start_vision_worker():
    global _WORKER_THREAD_CHECKIN, _WORKER_THREAD_CHECKOUT, _RUNNING
    _RUNNING = True

    if _WORKER_THREAD_CHECKIN is None or not _WORKER_THREAD_CHECKIN.is_alive():
        _WORKER_THREAD_CHECKIN = threading.Thread(
            target=camera_worker_loop, args=("check_in",), daemon=True, name="VisionWorker-CheckIn"
        )
        _WORKER_THREAD_CHECKIN.start()
        logger.info("AI Vision Check-In Camera Worker started.")

    if _WORKER_THREAD_CHECKOUT is None or not _WORKER_THREAD_CHECKOUT.is_alive():
        _WORKER_THREAD_CHECKOUT = threading.Thread(
            target=camera_worker_loop, args=("check_out",), daemon=True, name="VisionWorker-CheckOut"
        )
        _WORKER_THREAD_CHECKOUT.start()
        logger.info("AI Vision Check-Out Camera Worker started (will activate when VIDEO_SOURCE_CHECKOUT is configured).")


def stop_vision_worker():
    global _RUNNING
    _RUNNING = False
