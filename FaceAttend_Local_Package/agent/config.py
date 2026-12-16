"""
config.py — Centralised configuration loader for the recognition service.

Supports both SQLite (local dev) and MySQL (production).
Set DB_DRIVER=sqlite or DB_DRIVER=mysql in your .env file.
"""

import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env from the same directory as this file
_BASE_DIR = Path(__file__).resolve().parent
load_dotenv(_BASE_DIR / ".env")


def _get(key: str, default=None, cast=str):
    """Read an env var, cast it, or return default."""
    val = os.environ.get(key, None)
    if val is None:
        return default
    try:
        return cast(val)
    except (ValueError, TypeError) as exc:
        raise RuntimeError(
            f"[Config] Cannot parse env var '{key}' with value '{val}': {exc}"
        ) from exc


# ── Video sources (Dual Camera: Check-In vs Check-Out) ─────────
_raw_in = _get("VIDEO_SOURCE_CHECKIN", default=_get("VIDEO_SOURCE", default="0"))
try:
    VIDEO_SOURCE_CHECKIN = int(_raw_in)
except ValueError:
    VIDEO_SOURCE_CHECKIN = _raw_in

_raw_out = _get("VIDEO_SOURCE_CHECKOUT", default=None)
if _raw_out:
    try:
        VIDEO_SOURCE_CHECKOUT = int(_raw_out)
    except ValueError:
        VIDEO_SOURCE_CHECKOUT = _raw_out
else:
    VIDEO_SOURCE_CHECKOUT = None

# ── Database driver ────────────────────────────────────────────
DB_DRIVER = _get("DB_DRIVER", default="sqlite").lower()

if DB_DRIVER == "sqlite":
    _data_dir = _BASE_DIR / ".data"
    _data_dir.mkdir(parents=True, exist_ok=True)
    # Hide the data folder on Windows
    if os.name == "nt":
        import subprocess
        subprocess.run(["attrib", "+h", str(_data_dir)], capture_output=True)
    _default_DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data', 'database.sqlite'))
    raw_path = _get("DB_PATH", default=None)
    if raw_path and Path(raw_path).parent.exists():
        DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data', 'database.sqlite'))
    else:
        DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data', 'database.sqlite'))
    DATABASE_URL = f"sqlite:///{DB_PATH}"
    DB_HOST = DB_PORT = DB_NAME = DB_USER = DB_PASSWORD = None

else:
    DB_HOST     = _get("DB_HOST",     default="127.0.0.1")
    DB_PORT     = _get("DB_PORT",     default=3306,  cast=int)
    DB_NAME     = _get("DB_NAME",     default="attendance_db")
    DB_USER     = _get("DB_USER",     default="attendance_user")
    DB_PASSWORD = _get("DB_PASSWORD", default="")
    DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'data', 'database.sqlite'))
    DATABASE_URL = (
        f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}"
        f"@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"
    )

# ── Recognition tuning ─────────────────────────────────────────
# Cosine similarity threshold for CCTV cameras.
# 0.52: strict enough to block false positives (42-46% wrong-employee matches)
# while still catching correct employees at ceiling-angle/side-profile shots.
# Lower = more captures but risks wrong names. Higher = fewer but far more accurate.
CONFIDENCE_THRESHOLD          = _get("CONFIDENCE_THRESHOLD",          default=0.52, cast=float)
GUEST_CONFIDENCE_THRESHOLD    = _get("GUEST_CONFIDENCE_THRESHOLD",    default=0.30, cast=float)

# Near-miss range [NEAR_MISS_MIN, CONFIDENCE_THRESHOLD)

# Tightened to 0.40 — only genuinely plausible candidates get enrichment
NEAR_MISS_MIN                 = _get("NEAR_MISS_MIN",                 default=0.40, cast=float)

# Temporal voting: require 2 consecutive sampled frames of the same face
# before firing an attendance log. Prevents single-frame glare/blur matches.
# At FRAME_SAMPLE_INTERVAL=5 @ 25fps = 1 sample per 0.2s.
# VOTE_FRAMES=2 means face must be present for ~0.4s in a row.
VOTE_FRAMES                   = _get("VOTE_FRAMES",                   default=2,    cast=int)

COOLDOWN_SECONDS              = _get("COOLDOWN_SECONDS",              default=300,  cast=int)
UNKNOWN_FACE_COOLDOWN_MINUTES = _get("UNKNOWN_FACE_COOLDOWN_MINUTES", default=5,    cast=int)

# ── Frame sampling ─────────────────────────────────────────────
# Process every Nth frame. At 25fps, interval=5 → ~5 recognitions/sec.
FRAME_SAMPLE_INTERVAL = _get("FRAME_SAMPLE_INTERVAL", default=5, cast=int)

# ── Camera identifier & Mode ────────────────────────────────────
CAMERA_ID   = _get("CAMERA_ID",   default="cam_01")
CAMERA_MODE = _get("CAMERA_MODE", default="auto").lower()  # "auto", "check_in_only", or "check_out_only"

# ── InsightFace / model settings ───────────────────────────────
INSIGHTFACE_MODEL = _get("INSIGHTFACE_MODEL", default="buffalo_l")
DET_SIZE_W        = _get("DET_SIZE_W", default=640, cast=int)
DET_SIZE_H        = _get("DET_SIZE_H", default=640, cast=int)
DET_SIZE          = (DET_SIZE_W, DET_SIZE_H)

# GPU execution providers — falls back to CPU if CUDA is unavailable
ONNX_PROVIDERS = ["CUDAExecutionProvider", "CPUExecutionProvider"]

# ── Logging ────────────────────────────────────────────────────
LOG_FILE      = _get("LOG_FILE",      default=str(_BASE_DIR / "logs" / "recognition.log"))
LOG_LEVEL     = _get("LOG_LEVEL",     default="INFO")
LOG_ROTATION  = _get("LOG_ROTATION",  default="50 MB")
LOG_RETENTION = _get("LOG_RETENTION", default=10, cast=int)  # Cast to integer for loguru retention count

# ── Internal API (cache refresh + video enrollment endpoint) ───
API_PORT      = _get("API_PORT",      default=8765, cast=int)
API_HOST      = _get("API_HOST",      default="0.0.0.0")   # 0.0.0.0 = reachable from dashboard server


# ── Cloud / Local Backend API ─────────────────────────────────
CLOUD_API_URL = _get("CLOUD_API_URL", default="http://127.0.0.1:8080/api/v1/log-attendance")
API_SECRET    = _get("API_SECRET",    default="FA-loc-428efc8a8c18467b81dd2e1f8eda8c8f")


def print_config() -> None:
    """Print active configuration (masks password) — useful for debugging."""
    print("=" * 62)
    print("  Recognition Service — Active Configuration")
    print("=" * 62)
    print(f"  CHECK-IN CAMERA (ch 4): {VIDEO_SOURCE_CHECKIN}")
    print(f"  CHECK-OUT CAMERA (ch 2): {VIDEO_SOURCE_CHECKOUT}")
    print(f"  DB_DRIVER            : {DB_DRIVER.upper()}")
    if DB_DRIVER == "sqlite":
        print(f"  DB_PATH              : {DB_PATH}")
    else:
        print(f"  DB_HOST              : {DB_HOST}:{DB_PORT}/{DB_NAME}")
        print(f"  DB_USER              : {DB_USER}")
        print(f"  DB_PASSWORD          : {'*' * len(DB_PASSWORD)}")
    print(f"  CONFIDENCE_THRESHOLD          : {CONFIDENCE_THRESHOLD}")
    print(f"  COOLDOWN_SECONDS              : {COOLDOWN_SECONDS}s")
    print(f"  UNKNOWN_FACE_COOLDOWN_MINUTES : {UNKNOWN_FACE_COOLDOWN_MINUTES} min")
    print(f"  FRAME_SAMPLE_INTERVAL         : every {FRAME_SAMPLE_INTERVAL} frames")
    print(f"  INSIGHTFACE_MODEL             : {INSIGHTFACE_MODEL}")
    print(f"  DET_SIZE                      : {DET_SIZE}")
    print(f"  LOG_FILE                      : {LOG_FILE}")
    print("=" * 62)
