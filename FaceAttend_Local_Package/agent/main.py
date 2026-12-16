"""
main.py — Entry point for the AI Face Recognition Attendance Service.

Run:    python main.py

The service:
  1. Verifies database connectivity.
  2. Loads the InsightFace buffalo_l model (once).
  3. Opens the video source (webcam / test file / RTSP).
  4. Processes every Nth frame — detects faces, matches employees,
     and logs check-in / check-out events via the attendance engine.
  5. On RTSP stream failure, waits and retries automatically.
  6. Shuts down cleanly on SIGTERM (systemd stop).
  7. Runs a lightweight HTTP API on port API_PORT for instant cache refresh.
"""

from __future__ import annotations

import os
import sys

# Ensure current script folder is in sys.path for embedded Python
_current_dir = os.path.dirname(os.path.abspath(__file__))
if _current_dir not in sys.path:
    sys.path.insert(0, _current_dir)

import io
import time
import json
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Optional, Any

# ── Force UTF-8 stdout/stderr on Windows ──────────────────────────
# Windows cmd.exe defaults to cp1252 which can't encode emoji (✅ ❌ 🎯 etc.)
# This prevents UnicodeEncodeError crashes when loguru writes log messages.
try:
    if hasattr(sys.stdout, 'buffer'):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', line_buffering=True)
    if hasattr(sys.stderr, 'buffer'):
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', line_buffering=True)
except Exception:
    pass  # Already wrapped or running in a non-standard environment

# ── Silence FFmpeg / OpenCV at every level before any import ─────────────────
# Set all known env vars to suppress FFmpeg/OpenCV native C log output
os.environ["OPENCV_LOG_LEVEL"]       = "SILENT"
os.environ["OPENCV_FFMPEG_LOGLEVEL"] = "0"
os.environ["AV_LOG_FORCE_NOCOLOR"]   = "1"
os.environ["AV_LOG_LEVEL"]           = "0"
os.environ["AV_LOG_LEVEL_NUMERIC"]   = "0"
os.environ["FFREPORT"]               = ""
os.environ["OPENCV_VIDEOIO_DEBUG"]   = "0"

# Permanently redirect CRT file descriptor 2 (stderr) to NUL
# This MUST happen before cv2/FFmpeg is imported so no H264 decode errors
# can ever reach the console or the log file.
try:
    _devnull_fd = os.open(os.devnull, os.O_RDWR)
    os.dup2(_devnull_fd, 2)  # fd 2 = stderr → /dev/null
    os.close(_devnull_fd)
    # Also repoint Python's sys.stderr so loguru never inherits the old fd
    sys.stderr = open(os.devnull, 'w', encoding='utf-8', errors='replace')
except Exception:
    pass  # Non-POSIX or no permission — skip silently

import cv2
import numpy as np
from loguru import logger

# Suppress OpenCV internal logs (must be done AFTER import)
try:
    cv2.setLogLevel(0)
except Exception:
    pass

import config
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from . import database
else:
    try:
        from . import database
    except (ImportError, ValueError):
        import database
from attendance import AttendanceEngine
from detector import FaceDetector


import signal
from pathlib import Path


def _crop_face_frame(frame: np.ndarray, bbox: tuple, pad: float = 0.35) -> np.ndarray:
    """
    Crop a padded face region from the full camera frame.
    Returns a 320x320 face-centered crop for clean snapshot photos.
    pad=0.35 means 35% extra margin around the face bounding box.
    Falls back to full frame if crop fails.
    """
    if frame is None or frame.size == 0 or bbox is None:
        return frame
    try:
        x1, y1, x2, y2 = int(bbox[0]), int(bbox[1]), int(bbox[2]), int(bbox[3])
        h, w = frame.shape[:2]
        bw = x2 - x1
        bh = y2 - y1
        px = int(bw * pad)
        py = int(bh * pad)
        cx1 = max(0, x1 - px)
        cy1 = max(0, y1 - py)
        cx2 = min(w, x2 + px)
        cy2 = min(h, y2 + py)
        crop = frame[cy1:cy2, cx1:cx2]
        if crop.size == 0:
            return frame
        return cv2.resize(crop, (320, 320), interpolation=cv2.INTER_AREA)
    except Exception:
        return frame


def _is_frame_clear(frame: np.ndarray, bbox: Any = None, det_score: float = 1.0, min_det_score: float = 0.40, min_face_size: Optional[int] = None, min_sharpness: Optional[float] = None) -> bool:
    """
    Smart capture quality filter.
    Returns False if ANY of these quality checks fail:
      1. Frame is a glitch (solid black / blown-out white).
      2. Face detection confidence is below min_det_score.
      3. Face region is too small (width or height < min_face_size).
      4. Face region is blurry / motion-ghosted (Laplacian variance < min_sharpness).
    """
    if frame is None or frame.size == 0:
        return False

    # Resolve dynamic threshold settings from website config
    effective_min_size = min_face_size if min_face_size is not None else int(getattr(config, 'MIN_FACE_SIZE', 25))
    effective_min_sharp = min_sharpness if min_sharpness is not None else float(getattr(config, 'MIN_FACE_SHARPNESS', 30.0))

    try:
        # ── 1. Glitch / blown-out frame check ─────────────────────────
        mean_val = np.mean(frame)
        if mean_val < 10 or mean_val > 245:
            logger.debug(f"[SMART CAPTURE] Rejected — frame glitch (mean={mean_val:.1f})")
            return False

        # ── 2. Detection confidence check ─────────────────────────────
        if det_score < min_det_score:
            logger.info(f"⏭️ Skipped Face — low AI confidence ({det_score:.2f} < {min_det_score})")
            return False

        # ── 3. Minimum face size check ───────────────────────────────
        face_w: Optional[int] = None
        face_h: Optional[int] = None
        if bbox is not None:
            x1, y1, x2, y2 = [int(v) for v in bbox]
            face_w = x2 - x1
            face_h = y2 - y1
            if face_w < effective_min_size or face_h < effective_min_size:
                logger.info(f"⏭️ Skipped Face — too small / too far ({face_w}x{face_h}px < {effective_min_size}px)")
                return False

            h, w = frame.shape[:2]
            cx1, cy1 = max(0, x1), max(0, y1)
            cx2, cy2 = min(w, x2), min(h, y2)
            region = frame[cy1:cy2, cx1:cx2]
        else:
            region = frame

        if region.size == 0:
            return False

        # ── 4. Dynamic Sharpness (Anti-Motion Blur) Check ───────────────
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        variance = cv2.Laplacian(gray, cv2.CV_64F).var()

        if variance < effective_min_sharp:
            logger.info(f"⏭️ Skipped Face — motion blur / low sharpness (score {variance:.1f} < {effective_min_sharp})")
            return False

        logger.debug(f"[SMART CAPTURE] ✅ PASSED (variance={variance:.1f}, det={det_score:.2f}, size={face_w if bbox else '?'}px)")
        return True
    except Exception:
        return False


# ── Temporal Voting Buffer ─────────────────────────────────────────
class FaceVotingBuffer:
    """
    Per-identity voting buffer for multi-face frames.

    FIXED BUGS from v7.0:
      - v7.0 bug: When frame has 2+ faces, processing face2 reset face1's counter to 0.
        Fixed by separating the "end of frame" decay from the "per-face vote" logic.
        Use begin_frame() + vote_face() + end_frame() instead of a single vote() call.

      - v7.0 bug: required_votes=3 at FRAME_SAMPLE_INTERVAL=10, ~25fps means 1 frame
        analyzed every 0.4s. Person needs 3 × 0.4 = 1.2s visible in a row, but people
        walking past entrance are only visible ~0.5-0.8s. Changed to required_votes=2.

    Architecture:
      - Each tracked identity (employee_id) has its own independent counter.
      - begin_frame():  record which identities were seen this frame.
      - vote_face():    increment that identity's counter.
      - end_frame():    decay counters of identities NOT seen this frame by 1.
                        Fire confirmed events for any counter that reached required_votes.
    """

    def __init__(self, camera_id: str, required_votes: int) -> None:
        self._cam      = camera_id
        self._required = required_votes
        # employee_id -> consecutive vote count
        self._match_votes: dict[int, int] = {}
        # employee_id -> best similarity score seen (for reporting)
        self._match_best_sim: dict[int, float] = {}
        # near_miss employee_id -> consecutive vote count
        self._nm_votes: dict[int, int] = {}
        # which identities were seen in the current frame
        self._seen_match: set[int] = set()
        self._seen_nm:    set[int] = set()

    def begin_frame(self) -> None:
        """Call at the START of processing each sampled frame."""
        self._seen_match.clear()
        self._seen_nm.clear()

    def vote_face(self, employee_id: Optional[int], near_miss_id: Optional[int] = None, similarity: float = 0.0) -> None:
        """Call once per detected face within the frame."""
        if employee_id is not None:
            self._match_votes[employee_id] = self._match_votes.get(employee_id, 0) + 1
            # Keep track of the best similarity seen (use for reporting)
            if similarity > self._match_best_sim.get(employee_id, 0.0):
                self._match_best_sim[employee_id] = similarity
            self._seen_match.add(employee_id)

        if near_miss_id is not None:
            self._nm_votes[near_miss_id] = self._nm_votes.get(near_miss_id, 0) + 1
            self._seen_nm.add(near_miss_id)

    def end_frame(self) -> tuple[list[tuple[int, float]], list[int]]:
        """
        Call at the END of processing each sampled frame.
        Decays counters for identities not seen, then returns
        (confirmed_matches, confirmed_near_miss_ids).
        """
        # Decay counters for match identities not seen this frame
        for k in list(self._match_votes.keys()):
            if k not in self._seen_match:
                self._match_votes[k] = max(0, self._match_votes[k] - 1)
                if self._match_votes[k] == 0:
                    del self._match_votes[k]

        # Decay near-miss counters
        for k in list(self._nm_votes.keys()):
            if k not in self._seen_nm:
                self._nm_votes[k] = max(0, self._nm_votes[k] - 1)
                if self._nm_votes[k] == 0:
                    del self._nm_votes[k]

        # Collect confirmed matches
        confirmed_matches = [
            (eid, self._match_best_sim.get(eid, 0.0))
            for eid, cnt in list(self._match_votes.items())
            if cnt >= self._required
        ]
        for eid, _ in confirmed_matches:
            # Reset so they don't fire repeatedly while standing still
            self._match_votes[eid] = 0
            self._match_best_sim.pop(eid, None)

        # Collect confirmed near-misses
        confirmed_nm = [
            eid for eid, cnt in list(self._nm_votes.items())
            if cnt >= self._required
        ]
        for eid in confirmed_nm:
            self._nm_votes[eid] = 0

        return confirmed_matches, confirmed_nm

# ── Graceful shutdown ─────────────────────────────────────────
_SHUTDOWN = False

def _handle_sigterm(signum, frame):
    global _SHUTDOWN
    logger.info("SIGTERM received - shutting down gracefully ...")
    _SHUTDOWN = True

if hasattr(signal, 'SIGTERM'):
    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except Exception:
        pass


# ── Logging setup ─────────────────────────────────────────────
def _setup_logging() -> None:
    import warnings
    warnings.filterwarnings("ignore", category=FutureWarning)
    warnings.filterwarnings("ignore", category=UserWarning)

    # Suppress FFmpeg / OpenCV native decoder noise at OS level
    os.environ["OPENCV_LOG_LEVEL"]        = "SILENT"
    os.environ["OPENCV_FFMPEG_LOGLEVEL"]  = "0"
    os.environ["AV_LOG_FORCE_NOCOLOR"]    = "1"
    os.environ["AV_LOG_LEVEL"]            = "0"
    os.environ["AV_LOG_LEVEL_NUMERIC"]    = "0"
    os.environ["FFREPORT"]                = ""

    # Filter that blocks FFmpeg / H264 / HEVC native decoder spam lines
    _FFMPEG_NOISE = (
        "[h264 @", "[hevc @", "[avc @", "[rtsp @", "[tcp @",
        "[udp @", "[mjpeg @", "error while decoding MB",
        "concealing", "out of range", "CABAC_MAX_BIN",
        "cu_qp_delta", "Could not find ref with POC",
        "bytestream", "[mp4 @", "[mov @", "[swscaler @",
    )

    def _ffmpeg_filter(record) -> bool:
        msg = record["message"]
        return not any(token in msg for token in _FFMPEG_NOISE)

    log_file_str = str(config.LOG_FILE or "logs/agent.log")
    log_path = Path(log_file_str)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger.remove()
    log_level = str(config.LOG_LEVEL or "INFO")
    logger.add(
        sys.stdout,
        level=log_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level:<8}</level> | {message}",
        colorize=True,
        filter=_ffmpeg_filter,
    )
    logger.add(
        str(log_path),
        level=log_level,
        format="{time:YYYY-MM-DD HH:mm:ss} | {level:<8} | {message}",
        rotation=str(config.LOG_ROTATION or "10 MB"),
        retention=str(config.LOG_RETENTION or "30 days"),
        encoding="utf-8",
        filter=_ffmpeg_filter,
    )
    logger.info(f"Logging initialised -> {log_path}")


# ── Internal HTTP API (runs in a daemon thread) ───────────────
class _ApiHandler(BaseHTTPRequestHandler):
    """Tiny HTTP handler for the internal refresh and video enrollment API."""

    def log_message(self, format, *args):
        # Suppress default access log; loguru handles it
        pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-CSRF-TOKEN, Accept")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/api/refresh", "/api/refresh/"):
            try:
                employees = database.get_all_embeddings(force_refresh=True)
                count = len(employees)
                logger.info(f"[API] Cache refreshed via HTTP — {count} employee(s) active.")
                body = json.dumps({"status": "ok", "employees": count}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                logger.error(f"[API] Refresh error: {exc}")
                body = json.dumps({"status": "error", "message": str(exc)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

        elif self.path in ("/api/status", "/api/status/"):
            employees = database.get_all_embeddings()
            body = json.dumps({"status": "running", "employees": len(employees)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif self.path in ("/api/check-face", "/api/check-face/"):
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(length))
                b64 = body.get("frame", "")
                
                face_detected = False
                if b64 and _enroll_detector_ref:
                    import base64
                    img_bytes = base64.b64decode(b64)
                    img_arr   = np.frombuffer(img_bytes, np.uint8)
                    img       = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
                    if img is not None:
                        h, w = img.shape[:2]
                        if h < 320 or w < 320:
                            scale = max(320 / h, 320 / w)
                            img   = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_LANCZOS4)
                        faces = _enroll_detector_ref.detect_and_embed(img)
                        if faces:
                            face_detected = True

                resp_body = json.dumps({"status": "success", "face_detected": face_detected}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Content-Length", str(len(resp_body)))
                self.end_headers()
                self.wfile.write(resp_body)
            except Exception as exc:
                self.send_response(500)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(b'{"status":"error"}')

        else:
            self.send_response(404)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"status":"not_found"}')

    def do_POST(self):
        """Handle POST requests — currently supports /api/enroll for video enrollment."""
        if self.path in ("/api/enroll", "/api/enroll/"):
            try:
                length = int(self.headers.get("Content-Length", 0))
                body   = json.loads(self.rfile.read(length))

                employee_id = body.get("employee_id")
                frames_b64  = body.get("frames", [])
                cloud_url   = body.get("cloud_url", "")   # e.g. https://api.faceattend.example.com/api/v1/save-video-enrollment
                api_secret  = body.get("secret", getattr(config, "API_SECRET", ""))

                if not employee_id or not frames_b64:
                    raise ValueError("employee_id and frames are required")

                logger.info(f"[ENROLL] Video enrollment started: employee_id={employee_id}, {len(frames_b64)} frames")

                import base64
                import requests as _req
                collected_embeddings = []

                # Use the globally loaded detector (already warmed up)
                _det = _enroll_detector_ref

                for i, b64 in enumerate(frames_b64):
                    try:
                        img_bytes = base64.b64decode(b64)
                        img_arr   = np.frombuffer(img_bytes, np.uint8)
                        img       = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
                        if img is None:
                            continue
                        # Upscale if very small
                        h, w = img.shape[:2]
                        if h < 320 or w < 320:
                            scale = max(320 / h, 320 / w)
                            img   = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_LANCZOS4)

                        faces = _det.detect_and_embed(img) if _det else []
                        if not faces:
                            continue

                        # Take the largest detected face in the frame
                        best_face = max(faces, key=lambda f: (f.bbox[2] - f.bbox[0]) * (f.bbox[3] - f.bbox[1]))
                        emb = best_face.embedding
                        if emb is None or emb.size == 0:
                            continue

                        # Deduplicate — skip angles that are >90% similar to ones already collected
                        is_dup = any(
                            float(np.dot(emb, ex)) >= 0.90
                            for ex in collected_embeddings
                        )
                        if not is_dup:
                            collected_embeddings.append(emb)
                            logger.info(f"[ENROLL] Frame {i+1}/{len(frames_b64)}: new angle captured (total={len(collected_embeddings)})")
                        else:
                            logger.debug(f"[ENROLL] Frame {i+1}: duplicate angle, skipped")

                    except Exception as frame_err:
                        logger.warning(f"[ENROLL] Frame {i+1} error: {frame_err}")

                angles_saved = 0
                if collected_embeddings and cloud_url:
                    try:
                        payload = {
                            "secret"      : api_secret,
                            "employee_id" : employee_id,
                            "embeddings"  : [e.tolist() for e in collected_embeddings],
                        }
                        r = _req.post(cloud_url, json=payload, timeout=15)
                        result = r.json()
                        angles_saved = result.get("total_angles", len(collected_embeddings))
                        logger.info(f"[ENROLL] Saved {len(collected_embeddings)} angles → cloud ({r.status_code}): {result}")
                        # Force-refresh local embedding cache
                        database.get_all_embeddings(force_refresh=True)
                    except Exception as cloud_err:
                        logger.error(f"[ENROLL] Cloud save failed: {cloud_err}")
                        raise

                resp_body = json.dumps({
                    "status"       : "success",
                    "frames_sent"  : len(frames_b64),
                    "angles_saved" : angles_saved or len(collected_embeddings),
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(resp_body)

            except Exception as exc:
                logger.error(f"[ENROLL] Error: {exc}")
                err_body = json.dumps({"status": "error", "message": str(exc)}).encode()
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(err_body)

        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b'{"status":"not_found"}')

    def do_OPTIONS(self):
        """Handle CORS preflight from browser during video enrollment."""
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


# Global reference so the enroll handler can use the already-warmed-up detector
_enroll_detector_ref = None


def _start_api_server(detector_ref=None) -> None:
    """Start the lightweight HTTP API server in a background daemon thread."""
    global _enroll_detector_ref
    _enroll_detector_ref = detector_ref
    api_host = getattr(config, 'API_HOST', '127.0.0.1')
    if api_host == '0.0.0.0':
        api_host = '127.0.0.1'
    api_port = int(config.API_PORT or 5001)
    try:
        server = HTTPServer((api_host, api_port), _ApiHandler)
        logger.info(f"[API] Enrollment + refresh server listening on http://{api_host}:{api_port}")
        server.serve_forever()
    except Exception as exc:
        logger.warning(f"[API] Could not start API server on {api_host}:{api_port}: {exc}")


# ── Cloud config watcher thread ───────────────────────────────
def _cloud_config_watcher(detector: FaceDetector) -> None:
    """
    Dedicated background thread that polls the cloud API every 15 seconds
    with force_refresh=True for both Employees and Hospitality VIP Guests.
    Camera workers read config values directly — no coupling required.
    """
    logger.info("[CLOUD WATCHER] Started — polling every 15 s for config, employee & VIP guest updates.")
    while not _SHUTDOWN:
        try:
            database.get_all_embeddings(force_refresh=True, detector_instance=detector)
        except Exception as exc:
            logger.warning(f"[CLOUD WATCHER] Employee poll failed: {exc}")

        try:
            database.get_all_embeddings(background_fetch=True)
            import hospitality_sync
            hospitality_sync.sync_guests(force=True)
        except Exception as h_exc:
            logger.warning(f"[CLOUD WATCHER] Guest poll failed: {h_exc}")

        # Sleep in 1-second chunks so shutdown is instant
        for _ in range(15):
            if _SHUTDOWN:
                break
            time.sleep(1)
    logger.info("[CLOUD WATCHER] Stopped.")



# ── Non-blocking camera open (returns None on failure) ────────
class VideoCaptureThread:
    """
    Background daemon thread to continuously consume RTSP frames.
    This entirely prevents OpenCV/FFmpeg from buffering old frames
    when InsightFace model inference takes longer than the camera framerate.
    Guarantees that read() ALWAYS returns the absolute newest frame.
    """
    def __init__(self, source):
        self.source = source
        self.cap: Optional[cv2.VideoCapture] = None
        try:
            self.cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG)
        except Exception:
            self.cap = cv2.VideoCapture(self.source)
            
        if self.cap and self.cap.isOpened():
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        self.ret = False
        self.frame = None
        self.running = True
        self.lock = threading.Lock()
        
        if self.cap.isOpened():
            # Grab first frame to initialize
            self.ret, self.frame = self.cap.read()
            self.thread = threading.Thread(target=self._update, daemon=True)
            self.thread.start()

    def _update(self):
        while self.running:
            if self.cap is None or not self.cap.isOpened():
                break
            ret, frame = self.cap.read()
            with self.lock:
                self.ret = ret
                if ret:
                    self.frame = frame
            if not ret:
                time.sleep(0.1)

    def read(self):
        with self.lock:
            return self.ret, (self.frame.copy() if self.frame is not None else None)

    def isOpened(self):
        return self.cap.isOpened() if self.cap else False

    def release(self):
        self.running = False
        if hasattr(self, 'thread'):
            self.thread.join(timeout=1.0)
        if self.cap:
            self.cap.release()
            self.cap = None

def _try_open_capture(source: str) -> Optional[VideoCaptureThread]:
    """
    Attempt to open a video source once without blocking.
    Returns a VideoCaptureThread if successful, otherwise None.
    """
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
        "rtsp_transport;tcp"
        "|stimeout;5000000"
        "|max_delay;1000000"
        "|fflags;nobuffer+discardcorrupt"
        "|buffer_size;8192000"
        "|reorder_queue_size;1000"
        "|err_detect;ignore_err"
        "|loglevel;quiet"
        "|analyzeduration;1000000"
        "|probesize;1000000"
    )

    # Auto-encode RTSP passwords containing special characters (like @)
    # HikVision / Dahua installers often use passwords like "Smart@2020" which breaks URL parsing
    if isinstance(source, str) and source.startswith("rtsp://") and source.count("@") > 1:
        try:
            parts = source.rsplit("@", 1)
            creds_part = parts[0][7:]
            if ":" in creds_part:
                user, pwd = creds_part.split(":", 1)
                import urllib.parse
                # Only encode if it isn't already encoded
                if "%" not in pwd:
                    pwd = urllib.parse.quote(pwd)
                source = f"rtsp://{user}:{pwd}@{parts[1]}"
        except Exception:
            pass

    if not source:
        return None
    cap = VideoCaptureThread(source)
    if cap.isOpened():
        return cap
    cap.release()
    return None


# ── Single camera processing thread ───────────────────────────
def _camera_worker(
    initial_source,
    camera_id: str,
    event_mode: str,
    detector: FaceDetector,
    engine: AttendanceEngine,
) -> None:
    """
    Camera worker — fully hot-swappable.
    On every iteration it reads the live config value so a change
    made on the website is picked up within one retry cycle (≤ 5 s).
    _open_capture is non-blocking: if the source fails it returns None
    and the loop retries after 5 s — never getting trapped.
    """
    source      = initial_source
    cap         = None
    frame_count = 0
    sample_every = config.FRAME_SAMPLE_INTERVAL
    voter       = FaceVotingBuffer(camera_id, required_votes=getattr(config, 'VOTE_FRAMES', 3))

    logger.info(f"[{camera_id}] Camera worker started — mode={event_mode} | source={source}")

    while not _SHUTDOWN:

        # ── 1. Always check if cloud watcher updated the camera link ──
        live_source = (
            config.VIDEO_SOURCE_CHECKIN
            if event_mode == "check_in"
            else config.VIDEO_SOURCE_CHECKOUT
        )

        # Normalize empty string or None
        if live_source is not None and not str(live_source).strip():
            live_source = None

        if live_source != source:
            logger.info(f"[{camera_id}] Hot-swap detected: {source!r} -> {live_source!r}")
            if cap:
                cap.release()
                cap = None
            source = live_source

        # If camera source is blank or disabled, pause cleanly without spamming warnings
        if not source or not str(source).strip():
            if cap:
                cap.release()
                cap = None
            time.sleep(5)
            continue

        # ── 2. Open capture if not already open ───────────────────────

        if cap is None or not cap.isOpened():
            cap = _try_open_capture(source)
            if cap is None:
                logger.warning(f"[{camera_id}] Cannot open '{source}' — retrying in 5 s ...")
                time.sleep(5)
                continue   # Go back to step 1 — may already have a new link!
            frame_count = 0
            logger.info(f"[{camera_id}] Connected to: {source}")

        # ── 3. Grab frames ────────────────────────────────────────────
        # Using VideoCaptureThread, read() always returns the newest live frame immediately.
        ret, frame = cap.read()

        if not ret:
            logger.warning(f"[{camera_id}] Frame read failed — reopening in 5 s ...")
            cap.release()
            cap = None
            time.sleep(5)
            continue

        # ── 4. Quality gate: discard corrupted/useless RTSP frames ─────
        b, g, r = frame[:, :, 0], frame[:, :, 1], frame[:, :, 2]
        mean_r = float(np.mean(r))
        mean_g = float(np.mean(g))
        mean_b = float(np.mean(b))

        # Reject pink/magenta frames (RTSP color channel corruption)
        if (mean_r - mean_g) > 60 and (mean_r - mean_b) > 60:
            continue   # Pink/magenta corrupted frame — skip

        # Reject white/overexposed frames (all channels blown out)
        if mean_r > 230 and mean_g > 230 and mean_b > 230:
            continue   # White/overexposed frame — skip

        # Reject near-black frames (camera shutter / night mode artifact)
        if mean_r < 10 and mean_g < 10 and mean_b < 10:
            continue   # Near-black frame — skip

        # ── 5. Run face recognition on every Nth frame ────────────────
        frame_count += 1
        if frame_count % 50 == 0:
            logger.info(f"[{camera_id}] Heartbeat: Processed {frame_count} frames. Mean RGB: {mean_r:.0f}/{mean_g:.0f}/{mean_b:.0f}")

        effective_sample = max(1, int(getattr(config, 'FRAME_SAMPLE_INTERVAL', 8)))
        if frame_count % effective_sample != 0:
            continue

        # ── 5.5. Laplacian quality check (only on sampled frames) ─────
        # Detects two types of bad frames:
        #   • Block artifact / mosaic corruption: Laplacian variance >> 3000
        #   • Extreme motion blur:                Laplacian variance < 15
        # Normal clear frames score between 20 and 2000.
        try:
            _gray    = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            _lap_var = float(cv2.Laplacian(_gray, cv2.CV_64F).var())
            if _lap_var > 3000:
                logger.warning(f"[{camera_id}] Frame rejected: Mosaic corruption (Laplacian={_lap_var:.0f})")
                continue
            if _lap_var < 15:
                logger.warning(f"[{camera_id}] Frame rejected: Extreme blur or solid grey (Laplacian={_lap_var:.0f})")
                continue
            logger.info(f"[{camera_id}] Frame OK — Laplacian={_lap_var:.0f} R={mean_r:.0f} G={mean_g:.0f} B={mean_b:.0f}")
        except Exception:
            pass   # If check fails, proceed anyway

        employees = database.get_all_embeddings(force_refresh=False)
        # Build a fast lookup: employee_id -> {name, embedding}
        emp_lookup = {e['id']: e for e in (employees or [])}

        detected_faces = detector.process_frame(frame, employees or [])

        if detected_faces:
            logger.info(f"Face detected ({len(detected_faces)} face(s) in frame)")

        # ── Begin frame: reset seen-sets for this frame ──────────────
        voter.begin_frame()


        # ── Per-face voting (independent, no cross-resets) ───────────
        # Also collect near-miss metadata per employee_id for later enrichment
        near_miss_meta: dict[int, tuple[str, np.ndarray, float]] = {}

        for face in detected_faces:
            voter.vote_face(
                employee_id=face.employee_id,
                near_miss_id=face.near_miss_id,
                similarity=face.similarity,
            )
            # Track near-miss metadata (name, embedding, sim) so end_frame
            # can use it if a near-miss is confirmed
            if face.near_miss_id is not None:
                near_miss_meta[face.near_miss_id] = (
                    face.near_miss_name or '',
                    face.embedding,
                    face.near_miss_sim,
                )

        # ── End frame: decay + collect confirmed events ───────────────
        confirmed_matches, confirmed_nms = voter.end_frame()

        # Fire attendance events for confirmed matches
        # Full camera frame saved as snapshot with bounding box & name overlay
        for eid, best_sim in confirmed_matches:
            emp = emp_lookup.get(eid)
            if emp:
                logger.info(
                    f"[{camera_id}] ✅ CONFIRMED MATCH: {emp['full_name']} "
                    f"(id={eid}, sim={best_sim:.4f}) — logging attendance"
                )
                
                # Draw square and employee name on snapshot frame
                annotated_frame = frame.copy()
                try:
                    for face in detected_faces:
                        if face.employee_id == eid:
                            x1, y1, x2, y2 = [int(v) for v in face.bbox]
                            cv2.rectangle(annotated_frame, (x1, y1), (x2, y2), (0, 200, 80), 2)
                            cv2.putText(
                                annotated_frame,
                                f"{emp['full_name']} ({best_sim*100:.0f}%)",
                                (x1, max(25, y1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.7,
                                (0, 200, 80),
                                2,
                                cv2.LINE_AA,
                            )
                            break
                except Exception:
                    pass

                engine.process_match_explicit(
                    employee_id  =eid,
                    employee_name=emp['full_name'],
                    event_type   =event_mode,
                    confidence   =best_sim,
                    camera_id    =camera_id,
                    frame        =annotated_frame,
                )


        # Fire enrichment for confirmed near-misses
        for eid in confirmed_nms:
            meta = near_miss_meta.get(eid)
            if meta:
                nm_name, nm_emb, nm_sim = meta
                engine.process_near_miss_enrichment(
                    employee_id  =eid,
                    employee_name=nm_name,
                    embedding    =nm_emb,
                    similarity   =nm_sim,
                )

        # ── Step 1: Check for registered VIP Hospitality Guests FIRST ─────────
        recognized_guest_indices = set()
        for idx, face in enumerate(detected_faces):
            try:
                import hospitality_sync
                guest_match = hospitality_sync.match_guest(face.embedding)
                if guest_match is not None:
                    recognized_guest_indices.add(idx)
                    snap_bytes = None
                    
                    # Smart Capture for VIP Guest:
                    # Require clear frame (or fallback without blur lock if guest match is strong)
                    if _is_frame_clear(frame, face.bbox, det_score=face.det_score, min_det_score=0.35, min_sharpness=35.0):
                        try:
                            snap_frame = frame.copy()
                            x1, y1, x2, y2 = [int(v) for v in face.bbox]
                            # Draw aesthetic gold rectangle & name on full camera snapshot
                            cv2.rectangle(snap_frame, (x1, y1), (x2, y2), (11, 158, 245), 2)
                            cv2.putText(
                                snap_frame,
                                f"{guest_match['full_name']} ({guest_match['similarity']*100:.0f}%)",
                                (x1, max(25, y1 - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.7,
                                (11, 158, 245),
                                2,
                                cv2.LINE_AA,
                            )
                            _, buf = cv2.imencode('.jpg', snap_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                            snap_bytes = buf.tobytes()
                        except Exception:
                            pass

                    if snap_bytes is not None:
                        hospitality_sync.report_guest_seen(
                            guest_id=guest_match['id'],
                            confidence=guest_match['similarity'],
                            camera_id=camera_id,
                            snapshot_jpg_bytes=snap_bytes
                        )
                    else:
                        logger.debug(f"[VIP GUEST] Recognized {guest_match['full_name']} but waiting for sharper frame before logging visit...")
                    
                    # Clear employee/near-miss IDs so voter does not count this face as employee
                    face.employee_id = None
                    face.near_miss_id = None
            except Exception as h_err:
                logger.warning(f"Guest recognition check error: {h_err}")

        # ── Step 2: Process Unknown faces (faces that are neither employee nor VIP guest) ──
        for idx, face in enumerate(detected_faces):
            if idx in recognized_guest_indices:
                continue # Already recognized as VIP guest!

            # Check if this face is close to a guest (similarity >= 0.35)
            # If so, do not treat as unknown visitor
            try:
                import hospitality_sync
                if hospitality_sync.match_guest(face.embedding, threshold=0.35) is not None:
                    continue
            except Exception:
                pass

            if face.employee_id is None and face.near_miss_id is None:
                # Smart Capture: Read unknown face clarity / confidence threshold dynamically from website (default 0.50)
                unk_thresh = float(getattr(config, 'UNKNOWN_DET_SCORE', 0.50))
                if _is_frame_clear(frame, face.bbox, det_score=face.det_score, min_det_score=unk_thresh):
                    engine.process_unknown_face(
                        bbox     =face.bbox,
                        embedding=face.embedding,
                        det_score=face.det_score,
                        camera_id=camera_id,
                        frame    =frame,
                    )





    if cap:
        cap.release()
    logger.info(f"[{camera_id}] Capture thread stopped.")


# ── Main recognition loop ─────────────────────────────────────
def run_recognition_loop(detector: FaceDetector, engine: AttendanceEngine) -> None:
    # Start dedicated cloud config watcher
    watcher = threading.Thread(
        target=_cloud_config_watcher,
        args=(detector,),
        daemon=True,
    )
    watcher.start()

    threads = []

    t_in = threading.Thread(
        target=_camera_worker,
        args=(config.VIDEO_SOURCE_CHECKIN or "", "cam_check_in", "check_in", detector, engine),
        daemon=True,
    )
    threads.append(t_in)
    t_in.start()

    t_out = threading.Thread(
        target=_camera_worker,
        args=(config.VIDEO_SOURCE_CHECKOUT or "", "cam_check_out", "check_out", detector, engine),
        daemon=True,
    )
    threads.append(t_out)
    t_out.start()

    logger.info(f"Dual camera recognition system active with {len(threads)} camera thread(s).")

    while not _SHUTDOWN:
        time.sleep(1)


# ── Entry point ───────────────────────────────────────────────
def main() -> None:
    _setup_logging()
    logger.info("=" * 60)
    logger.info("  Ammar Al-saadi — AI Face Recognition Attendance Agent")
    logger.info("=" * 60)
    config.print_config()


    logger.info("Testing database connection ...")
    if not database.test_connection():
        logger.error("Cannot connect to database. Check .env config. Exiting.")
        sys.exit(1)
    logger.info("Database connection OK.")

    # Start API server immediately so health check on 8765 responds right away
    api_thread = threading.Thread(target=_start_api_server, daemon=True)
    api_thread.start()

    logger.info("Loading InsightFace model ...")
    detector          = FaceDetector()
    attendance_engine = AttendanceEngine()

    # Pass loaded detector reference to API server for video enrollment
    _enroll_detector_ref = detector
    logger.info("[API] Video enrollment endpoint now available with InsightFace model.")

    employees = database.get_all_embeddings(force_refresh=True)
    logger.info(f"{len(employees)} employee(s) loaded into recognition cache.")

    try:
        run_recognition_loop(detector, attendance_engine)
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt — shutting down.")
    except Exception as exc:
        logger.exception(f"Unexpected error: {exc}")
        sys.exit(1)

    logger.info("Service stopped.")


if __name__ == "__main__":
    main()
