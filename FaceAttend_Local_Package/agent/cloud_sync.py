import os
import io
import base64
import time
import requests
import numpy as np
from loguru import logger

# ── Local Backend API Config ───────────────────────────────────
CLOUD_API_URL = os.environ.get("CLOUD_API_URL", "http://127.0.0.1:8080/api/v1/log-attendance")
API_SECRET    = os.environ.get("API_SECRET", "")


def sync_attendance_to_cloud(
    employee_id: int,
    event_type: str,
    confidence: float,
    camera_id: str,
    frame=None,
) -> bool:
    """
    Send attendance record to central cloud website.
    Snapshot is encoded as base64 JPEG and included in the JSON body
    to avoid multipart/CSRF issues with Laravel on cPanel.
    """
    import config as _cfg

    cloud_url = getattr(_cfg, 'CLOUD_API_URL', 'https://api.faceattend.example.com/api/v1/log-attendance')
    secret    = getattr(_cfg, 'API_SECRET', '')

    payload = {
        "employee_id": employee_id,
        "event_type":  event_type,
        "confidence":  round(float(confidence), 6),
        "camera_id":   camera_id,
        "secret":      secret,
        "timestamp":   time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    # Encode snapshot frame as compressed JPEG (<50KB) so cPanel never drops it
    if frame is not None and isinstance(frame, np.ndarray) and frame.size > 0:
        try:
            import cv2
            h, w = frame.shape[:2]
            # Resize large 1080p frames to 720p max for fast upload
            if w > 960:
                scale = 960 / w
                frame_small = cv2.resize(frame, (960, int(h * scale)), interpolation=cv2.INTER_AREA)
            else:
                frame_small = frame

            ret, buf = cv2.imencode(".jpg", frame_small, [cv2.IMWRITE_JPEG_QUALITY, 70])
            if ret:
                payload["snapshot_b64"] = base64.b64encode(buf.tobytes()).decode("utf-8")
        except Exception as enc_err:
            logger.warning(f"[CLOUD] Snapshot encode error: {enc_err}")

    headers = {
        "User-Agent": "FaceAttend-Agent/2.0",
        "Accept":     "application/json",
        "Content-Type": "application/json",
        "Connection": "close",
    }

    try:
        import http_client
        res = http_client.post(CLOUD_API_URL, json=payload, headers=headers, timeout=8)
        if res.status_code == 200:
            result = res.json()
            snap_info = " + snapshot saved" if result.get("snapshot_saved") else ""
            logger.info(f"[CLOUD] Synced: {event_type} emp={employee_id}{snap_info}")
            return True
        else:
            logger.warning(f"[CLOUD] Sync failed: HTTP {res.status_code} — {res.text[:300]}")
            return False
    except Exception as e:
        logger.warning(f"[CLOUD] Sync error: {e}")
        return False


def sync_unknown_face_to_cloud(
    bbox: tuple,
    embedding: np.ndarray,
    det_score: float,
    camera_id: str,
    frame: np.ndarray,
) -> bool:
    """
    Crop, enhance, and upload unknown face snapshot + ArcFace embedding to central cloud website.
    """
    import json
    import cv2
    import config as _cfg
    from detector import encode_embedding

    cloud_url = os.environ.get("CLOUD_UNKNOWN_API_URL", "http://127.0.0.1:8080/api/v1/unknown-face")
    secret    = getattr(_cfg, 'API_SECRET', os.environ.get("API_SECRET", "FA-loc-428efc8a8c18467b81dd2e1f8eda8c8f"))

    snapshot_b64 = None
    if frame is not None and bbox is not None:
        try:
            snap_frame = frame.copy()
            x1, y1, x2, y2 = [int(v) for v in bbox]
            # Draw aesthetic red/coral bounding box and detection score for unknown face
            cv2.rectangle(snap_frame, (x1, y1), (x2, y2), (68, 68, 239), 2)
            cv2.putText(
                snap_frame,
                f"Unknown ({float(det_score)*100:.0f}%)",
                (x1, max(25, y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (68, 68, 239),
                2,
                cv2.LINE_AA,
            )

            ret, buf = cv2.imencode(".jpg", snap_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ret:
                snapshot_b64 = base64.b64encode(buf.tobytes()).decode("utf-8")
        except Exception as snap_err:
            logger.warning(f"[CLOUD UNKNOWN] Face snapshot error: {snap_err}")


    payload = {
        "secret":       secret,
        "camera_id":    camera_id,
        "det_score":    round(float(det_score), 4),
        "embedding":    encode_embedding(embedding),
        "snapshot_b64": snapshot_b64,
        "timestamp":    time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    headers = {
        "User-Agent":   "FaceAttend-Agent/2.0",
        "Accept":       "application/json",
        "Content-Type": "application/json",
    }

    try:
        import http_client
        res = http_client.post(cloud_url, json=payload, headers=headers, timeout=8)
        if res.status_code == 200:
            logger.info(f"[CLOUD UNKNOWN] Captured unknown face uploaded successfully ({camera_id})")
            return True
        else:
            logger.warning(f"[CLOUD UNKNOWN] Upload failed: HTTP {res.status_code} — {res.text[:300]}")
            return False
    except Exception as e:
        logger.warning(f"[CLOUD UNKNOWN] Upload error: {e}")
        return False


def enrich_employee_embedding(
    employee_id: int,
    embedding,
) -> bool:
    """
    Push a new camera-angle face embedding to the cloud to enrich the employee's
    multi-angle face profile. Called automatically when a near-miss (0.25–threshold)
    is detected — same person, different angle.

    The cloud merges this new angle into the employee's face_embedding array (capped at 10),
    so next time this same camera angle will score higher and get recognized correctly.
    The system literally teaches itself from every near-miss!
    """
    from detector import encode_embedding

    cloud_url = os.environ.get(
        "CLOUD_ENRICH_API_URL",
        "https://api.faceattend.example.com/api/v1/enrich-employee"
    )
    secret = os.environ.get("API_SECRET", "")

    payload = {
        "secret":      secret,
        "employee_id": employee_id,
        "embedding":   encode_embedding(embedding),
        "timestamp":   time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    headers = {
        "User-Agent":   "FaceAttend-Agent/2.0",
        "Accept":       "application/json",
        "Content-Type": "application/json",
    }

    try:
        res = requests.post(cloud_url, json=payload, headers=headers, timeout=6)
        if res.status_code == 200:
            logger.info(f"[ENRICH] New camera-angle embedding added for employee_id={employee_id} — recognition will improve!")
            return True
        else:
            logger.debug(f"[ENRICH] HTTP {res.status_code} — {res.text[:150]}")
            return False
    except Exception as e:
        logger.debug(f"[ENRICH] Push error: {e}")
        return False


def send_enrichment_candidate(
    employee_id: int,
    employee_name: str,
    embedding: np.ndarray,
    similarity: float,
) -> bool:
    """
    Send a near-miss embedding to the cloud dashboard for smart self-enrichment.
    This is the v7.0 upgrade of enrich_employee_embedding() — it includes the
    similarity score so the cloud can decide whether to accept or reject the angle.
    The cloud endpoint deduplicates before saving (cosine < 0.88 required).
    """
    import config as _cfg
    from detector import encode_embedding

    cloud_url = os.environ.get(
        "CLOUD_ENRICH_API_URL",
        "https://api.faceattend.example.com/api/v1/enrich-employee"
    )
    secret = getattr(_cfg, 'API_SECRET', os.environ.get("API_SECRET", ""))

    payload = {
        "secret":      secret,
        "employee_id": employee_id,
        "embedding":   encode_embedding(embedding),
        "similarity":  round(float(similarity), 6),
        "source":      "near_miss_auto",
        "timestamp":   time.strftime("%Y-%m-%d %H:%M:%S"),
    }

    headers = {
        "User-Agent":   "FaceAttend-Agent/7.0",
        "Accept":       "application/json",
        "Content-Type": "application/json",
    }

    try:
        res = requests.post(cloud_url, json=payload, headers=headers, timeout=6)
        if res.status_code == 200:
            logger.info(
                f"[ENRICH] Auto-enrichment accepted for {employee_name} "
                f"(id={employee_id}, sim={similarity:.4f})"
            )
            return True
        else:
            logger.debug(f"[ENRICH] HTTP {res.status_code} — {res.text[:150]}")
            return False
    except Exception as e:
        logger.debug(f"[ENRICH] Push error: {e}")
        return False
