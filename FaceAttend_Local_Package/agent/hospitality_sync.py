"""
hospitality_sync.py — VIP Guest Recognition module.

Completely separate from HR attendance system.
Downloads guest face embeddings from cloud, matches incoming faces,
and reports recognized returning guests to the Hospitality API.
"""

from __future__ import annotations

import json
import time
import base64
from typing import Optional
from datetime import datetime

import numpy as np
import requests
from loguru import logger

import config


# ── In-memory guest embedding cache & Cooldown ────────────────
_GUEST_CACHE: list[dict] = []
_GUEST_CACHE_TS: float = 0.0
_GUEST_CACHE_TTL: int = 20  # seconds

# Per-guest cooldown tracking: {guest_id: last_reported_timestamp}
_GUEST_LAST_SEEN: dict[int, float] = {}
GUEST_COOLDOWN_SECONDS: int = 180  # 3 minutes cooldown before reporting the same guest again



def _cosine_similarity(a: list | np.ndarray, b: list | np.ndarray) -> float:
    """Cosine similarity between two embedding vectors."""
    try:
        va = np.array(a, dtype=np.float32)
        vb = np.array(b, dtype=np.float32)
        na = np.linalg.norm(va)
        nb = np.linalg.norm(vb)
        if na < 1e-8 or nb < 1e-8:
            return 0.0
        return float(np.dot(va, vb) / (na * nb))
    except Exception:
        return 0.0


def _base_url() -> str:
    cloud = getattr(config, 'CLOUD_API_URL',
                    'http://127.0.0.1:8080/api/v1/log-attendance')
    return cloud.replace('/log-attendance', '')


def sync_guests(force: bool = False) -> list[dict]:
    """
    Fetch all active guest face embeddings from the cloud.
    Returns a list of dicts: {id, full_name, vip_level, property_type, embeddings: [[...], ...]}
    """
    global _GUEST_CACHE, _GUEST_CACHE_TS

    now = time.monotonic()
    if not force and (now - _GUEST_CACHE_TS) < _GUEST_CACHE_TTL:
        return _GUEST_CACHE

    api_secret = getattr(config, 'API_SECRET', '')
    url = f"{_base_url()}/hospitality/sync-guests"
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Accept': 'application/json',
    }

    try:
        import http_client
        res = http_client.get(url, params={'secret': api_secret},
                              headers={'Accept': 'application/json'}, timeout=15)
        if res.status_code != 200:
            return _GUEST_CACHE

        data = res.json()
        if data.get('status') != 'success':
            return _GUEST_CACHE

        guests_raw = data.get('guests', [])
        cache = []
        for g in guests_raw:
            raw_emb = g.get('face_embedding')
            if not raw_emb:
                continue

            try:
                decoded = json.loads(raw_emb) if isinstance(raw_emb, str) else raw_emb
            except Exception:
                continue

            # Normalize to list-of-arrays (multi-angle support)
            if decoded and isinstance(decoded[0], (int, float)):
                angles = [decoded]   # single angle
            else:
                angles = decoded     # multi-angle

            # Filter out malformed angles
            valid_angles = [a for a in angles if isinstance(a, list) and len(a) >= 128]
            if not valid_angles:
                continue

            cache.append({
                'id'            : g['id'],
                'full_name'     : g.get('full_name', 'Guest'),
                'vip_level'     : g.get('vip_level', 'none'),
                'property_type' : g.get('property_type', 'restaurant'),
                'embeddings'    : valid_angles,
            })

        # Track profile updates & new angles added per guest
        global _PREV_GUEST_ANGLES
        if '_PREV_GUEST_ANGLES' not in globals() or _PREV_GUEST_ANGLES is None:
            _PREV_GUEST_ANGLES = {}

        new_guest_angles = {}
        for g in cache:
            cnt = len(g.get('embeddings', []))
            new_guest_angles[g['id']] = (g['full_name'], cnt, g.get('vip_level', 'none'))

        if _PREV_GUEST_ANGLES:
            for g_id, (name, cnt, vip) in new_guest_angles.items():
                old_tuple = _PREV_GUEST_ANGLES.get(g_id)
                if old_tuple and cnt > old_tuple[1]:
                    diff = cnt - old_tuple[1]
                    logger.info(f"✨ [VIP GUEST PROFILE UPDATED] Added {diff} new face angle(s) to VIP guest {name}! (Now {cnt} angles enrolled)")
                elif not old_tuple:
                    logger.info(f"✨ [NEW VIP GUEST REGISTERED] Registered {name} ({vip}) with {cnt} face angle(s)!")

        _PREV_GUEST_ANGLES = new_guest_angles
        _GUEST_CACHE    = cache
        _GUEST_CACHE_TS = time.monotonic()

        company_name = data.get('company_name', 'System')
        account_type = data.get('account_type', 'both')
        total_guest_angles = sum(cnt for _, cnt, _ in new_guest_angles.values())

        if account_type in ['hotel', 'restaurant', 'hospitality', 'both']:
            icon = "🏨" if account_type == "hotel" else ("🍽️" if account_type == "restaurant" else "✨")
            type_label = "Hotel VIP Guests" if account_type == "hotel" else ("Restaurant VIP Guests" if account_type == "restaurant" else "VIP Guests")
            logger.info(f"{icon} [{company_name.upper()}] Synced {len(cache)} {type_label} from cloud ({total_guest_angles} face angles active).")

        # ── VIP Guest Config Sync (Independent from Employee Config) ──
        if data.get('camera_config'):
            cam_cfg = data['camera_config']
            
            # Sync VIP Guest Cooldown
            new_cd = cam_cfg.get('cooldown_seconds')
            if new_cd is not None:
                try:
                    cd_int = max(60, int(new_cd))  # Never allow less than 60 seconds (1 minute minimum)
                    if cd_int != getattr(config, 'GUEST_COOLDOWN_SECONDS', None):
                        config.GUEST_COOLDOWN_SECONDS = cd_int
                        import database
                        database._persist_env_var('GUEST_COOLDOWN_SECONDS', str(cd_int))
                        logger.info(f"Updated live VIP Guest Cooldown period: {cd_int} seconds (min floor: 60s)")
                except Exception:
                    pass

            # Sync VIP Guest Threshold
            new_thresh = cam_cfg.get('confidence_threshold')
            if new_thresh is not None:
                try:
                    thresh_float = float(new_thresh)
                    if thresh_float != getattr(config, 'GUEST_CONFIDENCE_THRESHOLD', None):
                        config.GUEST_CONFIDENCE_THRESHOLD = thresh_float
                        import database
                        database._persist_env_var('GUEST_CONFIDENCE_THRESHOLD', str(thresh_float))
                        logger.info(f"⚡ [CLOUD SYNC] Updated live VIP Guest Recognition Threshold: {int(thresh_float*100)}% ({thresh_float})")
                except Exception:
                    pass

            # Sync Unknown Face Quality / Clarity Detection Score
            new_det = cam_cfg.get('unknown_det_score')
            if new_det is not None:
                try:
                    det_float = float(new_det)
                    if det_float != getattr(config, 'UNKNOWN_DET_SCORE', None):
                        config.UNKNOWN_DET_SCORE = det_float
                        import database
                        database._persist_env_var('UNKNOWN_DET_SCORE', str(det_float))
                        logger.info(f"⚡ [CLOUD SYNC] Updated live Unknown Face Clarity Threshold: {int(det_float*100)}% ({det_float})")
                except Exception:
                    pass

            # Sync Minimum Face Size / Distance (Pixels)
            new_size = cam_cfg.get('min_face_size')
            if new_size is not None:
                try:
                    size_int = int(new_size)
                    if size_int != getattr(config, 'MIN_FACE_SIZE', None):
                        config.MIN_FACE_SIZE = size_int
                        import database
                        database._persist_env_var('MIN_FACE_SIZE', str(size_int))
                        logger.info(f"⚡ [CLOUD SYNC] Updated live Minimum Face Size: {size_int}px")
                except Exception:
                    pass

            # Sync Minimum Face Sharpness / Anti-Blur
            new_sharp = cam_cfg.get('min_face_sharpness')
            if new_sharp is not None:
                try:
                    sharp_float = float(new_sharp)
                    if sharp_float != getattr(config, 'MIN_FACE_SHARPNESS', None):
                        config.MIN_FACE_SHARPNESS = sharp_float
                        import database
                        database._persist_env_var('MIN_FACE_SHARPNESS', str(sharp_float))
                        logger.info(f"⚡ [CLOUD SYNC] Updated live Minimum Face Sharpness: {sharp_float}")
                except Exception:
                    pass

            # Sync Frame Sample Interval (Fast / Real-time walking recognition)
            new_interval = cam_cfg.get('frame_sample_interval')
            if new_interval is not None:
                try:
                    interval_int = max(1, int(new_interval))
                    if interval_int != getattr(config, 'FRAME_SAMPLE_INTERVAL', None):
                        config.FRAME_SAMPLE_INTERVAL = interval_int
                        import database
                        database._persist_env_var('FRAME_SAMPLE_INTERVAL', str(interval_int))
                        logger.info(f"⚡ [CLOUD SYNC] Updated live Frame Sample Interval: every {interval_int} frames")
                except Exception:
                    pass

        return cache


    except Exception as exc:
        logger.warning(f"[HOSPITALITY] Guest sync failed: {exc}")
        return _GUEST_CACHE



def match_guest(face_embedding: list | np.ndarray,
                threshold: Optional[float] = None) -> Optional[dict]:
    """
    Compare a detected face embedding against all registered guest profiles.
    Returns the best-matching guest dict (with 'similarity' key) or None.

    Guests are registered from real CCTV / door cameras, so we use threshold=0.30
    to match natural angles reliably.
    """
    # Read live from website config (allows full customization down to 0.20)
    raw = float(getattr(config, 'GUEST_CONFIDENCE_THRESHOLD', 0.35))
    
    if threshold is None:
        threshold = raw
    else:
        threshold = threshold

    guests = sync_guests()
    if not guests:
        return None

    emb = np.array(face_embedding, dtype=np.float32)
    best_sim = -1.0
    best_guest = None

    for guest in guests:
        max_sim = -1.0
        for angle_emb in guest.get('embeddings', []):
            sim = _cosine_similarity(emb, angle_emb)
            if sim > max_sim:
                max_sim = sim

        if max_sim > best_sim:
            best_sim = max_sim
            best_guest = guest

    if best_guest is not None:
        logger.debug(f"[HOSPITALITY] Best guest candidate: {best_guest['full_name']} (sim={best_sim:.4f}, required={threshold:.4f})")

    if best_sim >= threshold and best_guest is not None:
        logger.info(f"🏨 [HOSPITALITY MATCH] Identified VIP Guest: {best_guest['full_name']} (sim={best_sim:.4f} >= {threshold:.4f})")
        return {**best_guest, 'similarity': round(best_sim, 4)}

    return None



def report_guest_seen(guest_id: int,
                      confidence: float,
                      camera_id: str,
                      snapshot_jpg_bytes: Optional[bytes] = None) -> bool:
    """
    POST to /api/v1/hospitality/guest-seen to log the visit and
    trigger the SSE hot-reload on the Reception Live screen.
    Guarded with a 3-minute cooldown so it never spams multiple times
    for the same visit.
    """
    global _GUEST_LAST_SEEN

    now = datetime.now()
    monotonic_now = time.monotonic()
    last_reported = _GUEST_LAST_SEEN.get(guest_id, 0.0)
    cooldown = getattr(config, 'GUEST_COOLDOWN_SECONDS', GUEST_COOLDOWN_SECONDS)

    if (monotonic_now - last_reported) < cooldown:
        # Still in cooldown — skip reporting so the receptionist isn't spammed with popups
        return False

    _GUEST_LAST_SEEN[guest_id] = monotonic_now

    def _do_request():
        api_secret = getattr(config, 'API_SECRET', '')
        url = f"{_base_url()}/hospitality/guest-seen"
        headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
            'Accept': 'application/json',
        }

        payload = {
            'secret'    : api_secret,
            'guest_id'  : guest_id,
            'confidence': round(confidence, 4),
            'camera_id' : camera_id,
        }

        if snapshot_jpg_bytes is not None:
            import base64
            payload['snapshot_b64'] = base64.b64encode(snapshot_jpg_bytes).decode('utf-8')

        for attempt in range(1, 4):
            try:
                import http_client
                res = http_client.post(url, json=payload, headers=headers, timeout=15)
                if res.status_code == 200:
                    data = res.json()
                    if data.get('status') == 'cooldown':
                        logger.debug(f"[HOSPITALITY] ⏳ Guest '{data.get('guest', 'VIP')}' recognized (in cooldown window).")
                    else:
                        logger.info(
                            f"🏨 [HOSPITALITY] ✨ Returning VIP guest: {data.get('guest', 'Unknown')} "
                            f"({round(confidence * 100, 1)}%) — Visit #{data.get('total_visits', '?')} logged & snapshot saved!"
                        )
                    return
                else:
                    logger.warning(f"[HOSPITALITY] guest-seen API returned {res.status_code}")
                    break
            except Exception as exc:
                if attempt < 3:
                    time.sleep(1.0)
                else:
                    logger.warning(f"[HOSPITALITY] report_guest_seen failed after 3 attempts: {exc}")

    import threading
    threading.Thread(target=_do_request, daemon=True).start()
    return True
