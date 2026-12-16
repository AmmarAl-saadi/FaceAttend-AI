"""
database.py — Database access layer (SQLite + MySQL compatible).

Uses SQLAlchemy with raw SQL text queries. Handles dialect differences
between SQLite (dev) and MySQL (production) transparently.
"""

from __future__ import annotations

import json
import time
from datetime import date, datetime
from pathlib import Path
from typing import Optional

import requests
import numpy as np
from loguru import logger
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

import config
from detector import decode_embedding

__all__ = [
    "get_engine",
    "test_connection",
    "get_all_embeddings",
    "get_latest_log_today",
    "log_attendance",
    "create_employee",
    "update_employee_embedding",
]


def _persist_env_var(key: str, value: str) -> None:
    try:
        env_path = Path(__file__).parent / ".env"
        if not env_path.exists():
            return
        lines = env_path.read_text(encoding="utf-8").splitlines()
        updated = False
        new_lines = []
        for line in lines:
            if line.startswith(f"{key}="):
                new_lines.append(f"{key}={value}")
                updated = True
            else:
                new_lines.append(line)
        if not updated:
            new_lines.append(f"{key}={value}")
        env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    except Exception:
        pass



# ── Engine ────────────────────────────────────────────────────
_engine = None


def get_engine():
    global _engine
    if _engine is None:
        connect_args = {}
        if config.DB_DRIVER == "sqlite":
            # Enable WAL mode for better concurrency with timeout to prevent locks
            connect_args = {"check_same_thread": False, "timeout": 15}

        from sqlalchemy.pool import NullPool
        _engine = create_engine(
            config.DATABASE_URL,
            poolclass=NullPool if config.DB_DRIVER == "sqlite" else None,
            pool_pre_ping=True,
            connect_args=connect_args,
            echo=False,
        )

        # Enable WAL mode for SQLite
        if config.DB_DRIVER == "sqlite":
            with _engine.connect() as conn:
                conn.execute(text("PRAGMA journal_mode=WAL"))
                conn.execute(text("PRAGMA synchronous=NORMAL"))
                conn.execute(text("PRAGMA busy_timeout=10000"))
                conn.commit()

        logger.info(f"DB engine created -> {config.DATABASE_URL[:60]}...")
    return _engine


def test_connection() -> bool:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        _ensure_tables_exist()
        return True
    except Exception as exc:
        logger.error(f"DB connection test failed: {exc}")
        return False


def _ensure_tables_exist():
    """Automatically create essential tables if running on a fresh local SQLite file."""
    if config.DB_DRIVER != "sqlite":
        return
    try:
        with get_engine().connect() as conn:
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS employees (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    employee_code TEXT UNIQUE,
                    department TEXT,
                    position TEXT,
                    branch_id INTEGER,
                    shift_id INTEGER,
                    face_embedding TEXT NOT NULL,
                    photo_path TEXT,
                    is_active INTEGER DEFAULT 1,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                );
            """))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS attendance_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    employee_id INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    timestamp DATETIME NOT NULL,
                    camera_id TEXT DEFAULT 'cam_01',
                    confidence_score REAL DEFAULT 0.0,
                    snapshot_path TEXT,
                    FOREIGN KEY (employee_id) REFERENCES employees(id)
                );
            """))
            conn.commit()
    except Exception as err:
        logger.warning(f"Tables creation check: {err}")


# ── Datetime helpers (SQLite returns strings, MySQL returns objects) ───
def _parse_ts(ts) -> Optional[datetime]:
    """Convert whatever SQLite/MySQL gives us back into a datetime object."""
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts
    if isinstance(ts, str):
        # Try common formats
        for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(ts, fmt)
            except ValueError:
                continue
    return ts  # return as-is and let the caller handle it


def _now_str() -> str:
    """Return current datetime as ISO string (works as both Python value and SQL param)."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ── Employee embedding cache ──────────────────────────────────
_CACHE: list[dict] = []
_embeddings_cache: list[dict] = []
_last_cache_time: float = 0.0
_CACHE_TTL: int = 15   # seconds — fast refresh so "Assign to Employee" takes effect quickly


_PHOTO_CACHE = {}

def get_all_embeddings(force_refresh=False, background_fetch=False, detector_instance=None):
    """
    Returns the cached employees list.
    Only the background watcher should trigger a network fetch (background_fetch=True).
    The camera worker calls this with default args, and if the cache is empty,
    it simply returns an empty list immediately without blocking.
    """
    global _embeddings_cache, _last_cache_time, _PHOTO_CACHE

    # If this is not a background fetch or a forced refresh, never block the caller.
    if not force_refresh and not background_fetch:
        return _embeddings_cache or []

    # 1. Fetch from network (only if background_fetch or force_refresh)
    cloud_url = getattr(config, 'CLOUD_API_URL', 'http://127.0.0.1:8080/api/v1/log-attendance').replace('/log-attendance', '/sync-employees')
    api_secret = getattr(config, 'API_SECRET', '')

    cache = []

    # 1. Primary: Try fetching active face embeddings from Cloud API (api.faceattend.example.com)
    try:
        import http_client
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        res = http_client.get(cloud_url, params={'secret': api_secret}, headers=headers, timeout=15)
        if res.status_code == 200:
            data = res.json()
            if data.get('status') == 'success':
                # Check if any photo URL has changed — if so, bust the cache for that URL
                fresh_urls = {emp.get('photo_url') for emp in data.get('employees', []) if emp.get('photo_url')}
                stale_urls = set(_PHOTO_CACHE.keys()) - fresh_urls
                for url in stale_urls:
                    del _PHOTO_CACHE[url]
                    logger.info(f"Photo cache busted for old URL: {url}")

                for emp in data.get('employees', []):
                    emp_id = emp['id']
                    emb = decode_embedding(emp.get('face_embedding'))
                    
                    # ── Asynchronous Queue Processing (Bypasses Browser Security) ──
                    queued_frames = emp.get('queued_frames', [])
                    if queued_frames:
                        logger.info(f"⏳ Found {len(queued_frames)} queued video frames for {emp['full_name']}... Processing with relaxed enrollment detection!")
                        collected_embeddings = []
                        import cv2
                        for idx, q_url in enumerate(queued_frames):
                            try:
                                img_res = requests.get(q_url, headers=headers, timeout=10)
                                logger.info(f"  [frame {idx}] HTTP {img_res.status_code} | size={len(img_res.content)} bytes")
                                if img_res.status_code == 200:
                                    img_arr = np.frombuffer(img_res.content, np.uint8)
                                    img = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
                                    if img is not None:
                                        if detector_instance is not None:
                                            d = detector_instance
                                        else:
                                            import detector
                                            d = detector.FaceDetector()
                                        # Use ENROLLMENT mode — relaxed det_thresh=0.35 for side profiles
                                        emb_result = d.get_enrollment_embedding(img)
                                        if emb_result is not None:
                                            collected_embeddings.append(emb_result)
                                            logger.info(f"  [frame {idx}] ✅ Face detected & embedded!")
                                        else:
                                            logger.warning(f"  [frame {idx}] ❌ No face detected (even at 0.35 threshold)")
                                    else:
                                        logger.warning(f"  [frame {idx}] ❌ Could not decode image bytes")
                                else:
                                    logger.warning(f"  [frame {idx}] ❌ HTTP error {img_res.status_code}")
                            except Exception as q_err:
                                logger.warning(f"  [frame {idx}] ❌ Exception: {q_err}")

                        logger.info(f"[QUEUE] {emp['full_name']}: {len(collected_embeddings)}/{len(queued_frames)} faces extracted.")
                        if collected_embeddings:
                            logger.info(f"✅ Extracted {len(collected_embeddings)} HD angles for {emp['full_name']}! Uploading to Cloud...")
                            cloud_save_url = cloud_url.replace('/sync-employees', '/save-video-enrollment')
                            try:
                                payload = {
                                    "secret"      : api_secret,
                                    "employee_id" : emp_id,
                                    "embeddings"  : [e.tolist() for e in collected_embeddings],
                                }
                                push_res = requests.post(cloud_save_url, json=payload, headers=headers, timeout=15)
                                logger.info(f"[UPLOAD] save-video-enrollment → HTTP {push_res.status_code}: {push_res.text[:200]}")
                                if push_res.status_code == 200:
                                    logger.info(f"🚀 Successfully uploaded {len(collected_embeddings)} angles! Cloud queue cleared.")
                                    # We don't append to cache immediately; it'll naturally sync on the next 30s poll.
                                    continue
                            except Exception as u_err:
                                logger.error(f"Failed to upload queue embeddings: {u_err}")
                        else:
                            logger.warning(f"[QUEUE] All {len(queued_frames)} frames failed face detection. Frames left on server for retry.")

                    # If cloud embedding is empty (and no queue), check in-memory photo cache or download & compute
                    if emb is None and emp.get('photo_url'):
                        photo_url = emp['photo_url']
                        if photo_url in _PHOTO_CACHE:
                            emb = _PHOTO_CACHE[photo_url]
                        else:
                            try:
                                import cv2
                                if hasattr(http_client.session, 'get'):
                                    img_res = http_client.get(photo_url, headers=headers, timeout=15)
                                else:
                                    img_res = requests.get(photo_url, headers=headers, timeout=15)
                                if img_res.status_code == 200:
                                    img_arr = np.frombuffer(img_res.content, np.uint8)
                                    img = cv2.imdecode(img_arr, cv2.IMREAD_COLOR)
                                    if img is not None:
                                        # Upscale small photos for better face embedding quality
                                        h, w = img.shape[:2]
                                        if h < 320 or w < 320:
                                            scale = max(320 / h, 320 / w)
                                            new_w = int(w * scale)
                                            new_h = int(h * scale)
                                            img = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_LANCZOS4)
                                            logger.info(f"Upscaled {emp['full_name']} photo from {w}x{h} to {new_w}x{new_h} for better accuracy")
                                        if detector_instance is not None:
                                            d = detector_instance
                                        else:
                                            import detector
                                            d = detector.FaceDetector()
                                        faces = d.detect_and_embed(img)
                                        if faces:
                                            emb = faces[0].embedding
                                            _PHOTO_CACHE[photo_url] = emb
                                            logger.info(f"Successfully generated AI face vector for {emp['full_name']} from photo!")
                            except Exception as photo_err:
                                logger.warning(f"Failed to auto-embed photo for {emp['full_name']}: {photo_err}")

                    if emb is not None:
                        cache.append({
                            "id"        : emp_id,
                            "full_name" : emp['full_name'],
                            "embedding" : emb,
                        })
                # Dynamic Cloud Camera Source Sync
                if data.get('camera_config'):
                    cam_cfg = data['camera_config']
                    new_in  = cam_cfg.get('video_source_checkin')
                    new_out = cam_cfg.get('video_source_checkout')
                    new_cd  = cam_cfg.get('cooldown_seconds')

                    norm_in = new_in.strip() if isinstance(new_in, str) and new_in.strip() else None
                    curr_in = str(getattr(config, 'VIDEO_SOURCE_CHECKIN', '')).strip() or None
                    if norm_in != curr_in:
                        config.VIDEO_SOURCE_CHECKIN = norm_in or "0"
                        logger.info(f"Updated live Check-In Camera source: {norm_in}")

                    norm_out = new_out.strip() if isinstance(new_out, str) and new_out.strip() else None
                    curr_out = str(getattr(config, 'VIDEO_SOURCE_CHECKOUT', '') or '').strip() or None
                    if norm_out != curr_out:
                        config.VIDEO_SOURCE_CHECKOUT = norm_out
                        logger.info(f"Updated live Check-Out Camera source: {norm_out}")


                    if new_cd is not None:
                        try:
                            cd_int = int(new_cd)
                            if cd_int != getattr(config, 'COOLDOWN_SECONDS', None):
                                config.COOLDOWN_SECONDS = cd_int
                                _persist_env_var('COOLDOWN_SECONDS', str(cd_int))
                                logger.info(f"Updated live Employee Cooldown period: {cd_int} seconds")
                        except ValueError:
                            pass

                    new_unk_cd = cam_cfg.get('unknown_cooldown_minutes')
                    if new_unk_cd is not None:
                        try:
                            unk_int = int(new_unk_cd)
                            if unk_int != getattr(config, 'UNKNOWN_FACE_COOLDOWN_MINUTES', None):
                                config.UNKNOWN_FACE_COOLDOWN_MINUTES = unk_int
                                logger.info(f"Updated live Unknown Face Cooldown: {unk_int} minutes")
                        except ValueError:
                            pass
                    new_thresh = cam_cfg.get('confidence_threshold')
                    if new_thresh is not None:
                        try:
                            thresh_float = float(new_thresh)
                            if thresh_float != getattr(config, 'CONFIDENCE_THRESHOLD', None):
                                config.CONFIDENCE_THRESHOLD = thresh_float
                                _persist_env_var('CONFIDENCE_THRESHOLD', str(thresh_float))
                                logger.info(f"⚡ [CLOUD SYNC] Updated live Employee Recognition Threshold: {int(thresh_float*100)}% ({thresh_float})")
                        except ValueError:
                            pass

                    new_det = cam_cfg.get('unknown_det_score')
                    if new_det is not None:
                        try:
                            det_float = float(new_det)
                            if det_float != getattr(config, 'UNKNOWN_DET_SCORE', None):
                                config.UNKNOWN_DET_SCORE = det_float
                                _persist_env_var('UNKNOWN_DET_SCORE', str(det_float))
                                logger.info(f"⚡ [CLOUD SYNC] Updated live Unknown Face Clarity Threshold: {int(det_float*100)}% ({det_float})")
                        except ValueError:
                            pass

                    new_size = cam_cfg.get('min_face_size')
                    if new_size is not None:
                        try:
                            size_int = int(new_size)
                            if size_int != getattr(config, 'MIN_FACE_SIZE', None):
                                config.MIN_FACE_SIZE = size_int
                                _persist_env_var('MIN_FACE_SIZE', str(size_int))
                                logger.info(f"⚡ [CLOUD SYNC] Updated live Minimum Face Size: {size_int}px")
                        except ValueError:
                            pass

                    new_sharp = cam_cfg.get('min_face_sharpness')
                    if new_sharp is not None:
                        try:
                            sharp_float = float(new_sharp)
                            if sharp_float != getattr(config, 'MIN_FACE_SHARPNESS', None):
                                config.MIN_FACE_SHARPNESS = sharp_float
                                _persist_env_var('MIN_FACE_SHARPNESS', str(sharp_float))
                                logger.info(f"⚡ [CLOUD SYNC] Updated live Minimum Face Sharpness: {sharp_float}")
                        except ValueError:
                            pass


                # Check for profile updates & new angles added per employee
                global _PREV_ANGLES
                if '_PREV_ANGLES' not in globals() or _PREV_ANGLES is None:
                    _PREV_ANGLES = {}

                new_angles = {}
                for e in cache:
                    cnt = len(e['embedding']) if isinstance(e.get('embedding'), list) else 1
                    new_angles[e['id']] = (e['full_name'], cnt)

                if _PREV_ANGLES:
                    for emp_id, (name, cnt) in new_angles.items():
                        old_tuple = _PREV_ANGLES.get(emp_id)
                        if old_tuple and cnt > old_tuple[1]:
                            diff = cnt - old_tuple[1]
                            logger.info(f"🧠 [AI PROFILE UPDATED] Added {diff} new face angle(s) to {name}'s profile! (Now {cnt} angles enrolled)")
                        elif not old_tuple:
                            logger.info(f"👤 [NEW EMPLOYEE ENROLLED] Enrolled {name} with {cnt} initial face angle(s)!")

                _PREV_ANGLES = new_angles
                _embeddings_cache = cache
                _last_cache_time = time.monotonic()
                company_name = data.get('company_name', 'Company')
                account_type = data.get('account_type', 'both')
                total_angles = sum(cnt for _, cnt in new_angles.values())

                if account_type in ['attendance', 'both']:
                    logger.info(f"👥 [{company_name.upper()}] Synced {len(cache)} employee(s) from cloud ({total_angles} face angles active).")

                return cache

        else:
            logger.warning(f"Cloud embedding sync HTTP {res.status_code}: {res.text[:100]}")
    except Exception as err:
        logger.warning(f"Cloud embedding sync fallback to local DB: {err}")

    # 2. Secondary: Fallback to local database if offline
    try:
        with get_engine().connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, full_name, face_embedding "
                    "FROM employees "
                    "WHERE is_active = 1 AND face_embedding IS NOT NULL"
                )
            ).fetchall()

        for row in rows:
            emb_str = row.face_embedding if hasattr(row, 'face_embedding') else row[2]
            if emb_str in (None, '', '[]'):
                continue
            emb = decode_embedding(emb_str)
            if emb is not None:
                cache.append({
                    "id"        : row.id if hasattr(row, 'id') else row[0],
                    "full_name" : row.full_name if hasattr(row, 'full_name') else row[1],
                    "embedding" : emb,
                })

        _embeddings_cache = cache
        _last_cache_time = time.monotonic()
        logger.info(f"Embedding cache refreshed from local DB - {len(cache)} active employee(s).")
        return cache
    except Exception as exc:
        logger.error(f"Failed to load embeddings: {exc}")
        return _embeddings_cache


# ── Attendance logs ───────────────────────────────────────────
def get_latest_log_today(employee_id: int, camera_id: Optional[str] = None) -> Optional[dict]:
    """Return the most recent attendance_log row for employee today (optionally filtered by camera_id), or None."""
    today = date.today().isoformat()   # "YYYY-MM-DD"
    query = (
        "SELECT id, event_type, timestamp, camera_id "
        "FROM attendance_logs "
        "WHERE employee_id = :emp_id "
        "  AND DATE(timestamp) = :today "
    )
    params = {"emp_id": employee_id, "today": today}
    if camera_id:
        query += "  AND camera_id = :cam "
        params["cam"] = camera_id
    query += "ORDER BY timestamp DESC LIMIT 1"

    try:
        with get_engine().connect() as conn:
            row = conn.execute(text(query), params).fetchone()

        if row is None:
            return None

        ts = _parse_ts(row[2] if not hasattr(row, 'timestamp') else row.timestamp)
        return {
            "id"         : row[0] if not hasattr(row, 'id') else row.id,
            "event_type" : row[1] if not hasattr(row, 'event_type') else row.event_type,
            "timestamp"  : ts,
        }
    except SQLAlchemyError as exc:
        logger.error(f"get_latest_log_today({employee_id}) failed: {exc}")
        return None


def log_attendance(
    employee_id   : int,
    event_type    : str,
    confidence    : float,
    camera_id     : str = config.CAMERA_ID,
    timestamp     : Optional[datetime] = None,
    frame         : Optional[np.ndarray] = None,
) -> Optional[int]:
    """Insert a new attendance_logs row and save event snapshot image. Returns new row id or None on failure."""
    if event_type not in ("check_in", "check_out"):
        raise ValueError(f"Invalid event_type: '{event_type}'")
    ts = timestamp or datetime.now()
    ts_str = ts.strftime("%Y-%m-%d %H:%M:%S")

    # Save snapshot image file
    snapshot_rel_path = None
    if frame is not None and frame.size > 0:
        try:
            storage_dir = Path(__file__).resolve().parent / ".snapshots"
            storage_dir.mkdir(parents=True, exist_ok=True)
            filename = f"log_{employee_id}_{int(time.time())}.jpg"
            save_file = storage_dir / filename
            import cv2
            cv2.imwrite(str(save_file), frame)
            snapshot_rel_path = f"snapshots/{filename}"
        except Exception as exc:
            logger.warning(f"Could not save snapshot frame: {exc}")

    try:
        with get_engine().begin() as conn:
            result = conn.execute(
                text(
                    "INSERT INTO attendance_logs "
                    "  (employee_id, event_type, timestamp, camera_id, confidence_score, snapshot_path) "
                    "VALUES (:emp, :evt, :ts, :cam, :conf, :snap)"
                ),
                {
                    "emp" : employee_id,
                    "evt" : event_type,
                    "ts"  : ts_str,
                    "cam" : camera_id,
                    "conf": round(confidence, 6),
                    "snap": snapshot_rel_path,
                },
            )
        logger.info(
            f"[{event_type.upper()}] emp={employee_id} "
            f"conf={confidence:.4f} cam={camera_id} ts={ts_str} snap={snapshot_rel_path}"
        )
        return result.lastrowid
    except SQLAlchemyError as exc:
        logger.error(f"log_attendance failed: {exc}")
        return None


# ── Employee management (used by enroll.py) ───────────────────
def create_employee(
    full_name      : str,
    face_embedding : np.ndarray,
    department     : Optional[str] = None,
    photo_path     : Optional[str] = None,
) -> Optional[int]:
    """Insert a new employee. Returns new id or None."""
    emb_json = json.dumps(face_embedding.tolist())
    now_str  = _now_str()
    try:
        with get_engine().begin() as conn:
            result = conn.execute(
                text(
                    "INSERT INTO employees "
                    "  (full_name, department, face_embedding, photo_path, created_at, updated_at) "
                    "VALUES (:name, :dept, :emb, :photo, :now, :now)"
                ),
                {
                    "name" : full_name,
                    "dept" : department,
                    "emb"  : emb_json,
                    "photo": photo_path,
                    "now"  : now_str,
                },
            )
        logger.info(f"Employee created: id={result.lastrowid} name='{full_name}'")
        return result.lastrowid
    except SQLAlchemyError as exc:
        logger.error(f"create_employee failed: {exc}")
        return None


def update_employee_embedding(employee_id: int, face_embedding: np.ndarray) -> bool:
    """Update an existing employee's face embedding. Returns True on success."""
    emb_json = json.dumps(face_embedding.tolist())
    now_str  = _now_str()
    try:
        with get_engine().begin() as conn:
            conn.execute(
                text(
                    "UPDATE employees "
                    "SET face_embedding = :emb, updated_at = :now "
                    "WHERE id = :id"
                ),
                {"emb": emb_json, "now": now_str, "id": employee_id},
            )
        logger.info(f"Employee id={employee_id} embedding updated.")
        return True
    except SQLAlchemyError as exc:
        logger.error(f"update_employee_embedding({employee_id}) failed: {exc}")
        return False
