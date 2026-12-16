"""
attendance.py — Attendance event state machine & isolated unknown face tracking.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import numpy as np
from scipy.spatial.distance import cosine
from loguru import logger

import config
import database


class AttendanceEngine:
    def __init__(self) -> None:
        # In-memory cooldown tracker for employees: (employee_id, camera_id) -> datetime
        self._last_log: dict[tuple[int, str], datetime] = {}
        # In-memory recent unknown face memory: list of (embedding, timestamp, camera_id)
        self._recent_unknown_faces: list[tuple[np.ndarray, datetime, str]] = []
        # Near-miss enrichment cooldown: employee_id -> datetime (don't spam same enrichment)
        self._last_enrichment: dict[int, datetime] = {}

    def process_match_explicit(
        self,
        employee_id  : int,
        employee_name: str,
        event_type   : str,
        confidence   : float,
        camera_id    : str,
        now          : Optional[datetime] = None,
        frame        : Optional[np.ndarray] = None,
    ) -> Optional[str]:
        """Process match for an explicit event camera (Check-In or Check-Out)."""
        now = now or datetime.now()
        cooldown_sec = getattr(config, 'COOLDOWN_SECONDS', 15)
        key = (employee_id, camera_id)

        # 1. High-performance in-memory per-(employee, camera) cooldown check
        if key in self._last_log:
            elapsed_sec = (now - self._last_log[key]).total_seconds()
            if elapsed_sec < cooldown_sec:
                rem = int(cooldown_sec - elapsed_sec)
                logger.info(
                    f"[COOLDOWN] {employee_name} on {camera_id} — {rem}s remaining (cooldown={cooldown_sec}s)"
                )
                return None

        # 2. Database fallback check (backup in case service restarted)
        latest_of_event = database.get_latest_log_today(employee_id, camera_id=camera_id)
        if latest_of_event is not None and latest_of_event.get("timestamp"):
            elapsed = now - latest_of_event["timestamp"]
            if elapsed < timedelta(seconds=cooldown_sec):
                rem = int(cooldown_sec - elapsed.total_seconds())
                logger.info(
                    f"[COOLDOWN] {employee_name} on {camera_id} — {rem}s remaining (DB fallback)"
                )
                self._last_log[key] = latest_of_event["timestamp"]
                return None

        self._last_log[key] = now
        return self._log(employee_id, employee_name, event_type, confidence, camera_id, now, frame)

    def process_unknown_face(
        self,
        bbox: tuple,
        embedding: np.ndarray,
        det_score: float,
        camera_id: str,
        frame: Optional[np.ndarray] = None,
        now: Optional[datetime] = None,
    ) -> bool:
        """
        Process and upload unknown face using PER-CAMERA + PER-PERSON face embedding isolation.
        - Check-In & Check-Out cameras operate completely independently.
        - Different visitors walking past the same camera 1 sec apart are ALL captured.
        - The SAME unknown visitor standing in front of the SAME camera is captured only once per 5 minutes.
        """
        now = now or datetime.now()
        unk_cooldown_sec = getattr(config, 'UNKNOWN_FACE_COOLDOWN_MINUTES', 5) * 60

        # Require minimum 35% face detection score (sensitive for distant/angled CCTV)
        if det_score < 0.35:
            return False


        # Clean up expired unknown face memory (> 15 minutes old)
        self._recent_unknown_faces = [
            (emb, ts, cam) for (emb, ts, cam) in self._recent_unknown_faces
            if (now - ts).total_seconds() < 900
        ]

        # Compare face embedding against recent unknown visitors ON THIS SPECIFIC CAMERA
        if embedding is not None:
            for past_emb, past_ts, past_cam in self._recent_unknown_faces:
                if past_cam == camera_id:
                    elapsed = (now - past_ts).total_seconds()
                    if elapsed < unk_cooldown_sec and past_emb is not None:
                        sim = float(1.0 - cosine(embedding, past_emb))
                        if sim >= 0.50:
                            # Same unknown person standing in front of THIS camera
                            return False

        # New unique unknown person for THIS camera — record embedding and upload to cloud!
        if embedding is not None:
            self._recent_unknown_faces.append((embedding, now, camera_id))

        logger.info(
            f"[UNKNOWN FACE] Unique unrecognized visitor on {camera_id} (score={det_score:.3f}) "
            f"— capturing, enhancing & syncing to cloud..."
        )

        try:
            from cloud_sync import sync_unknown_face_to_cloud
            return sync_unknown_face_to_cloud(bbox, embedding, det_score, camera_id, frame)
        except Exception as err:
            logger.warning(f"Unknown face cloud sync error: {err}")
            return False

    def process_near_miss_enrichment(
        self,
        employee_id: int,
        employee_name: str,
        embedding: np.ndarray,
        similarity: float,
        now: Optional[datetime] = None,
    ) -> None:
        """
        Silently send a near-miss face embedding to the cloud for self-enrichment.
        Runs in a background thread so it never blocks the recognition loop.
        Cooldown: 10 minutes per employee to avoid flooding the API.
        """
        now = now or datetime.now()
        cooldown_sec = 600  # 10 minutes

        last = self._last_enrichment.get(employee_id)
        if last and (now - last).total_seconds() < cooldown_sec:
            return  # Already sent a recent enrichment for this employee

        self._last_enrichment[employee_id] = now

        import threading
        def _send():
            try:
                from cloud_sync import send_enrichment_candidate
                send_enrichment_candidate(employee_id, employee_name, embedding, similarity)
            except Exception as err:
                logger.debug(f"[ENRICH] Background enrichment failed for {employee_name}: {err}")

        threading.Thread(target=_send, daemon=True).start()
        logger.info(
            f"[ENRICH] Queued silent enrichment for {employee_name} "
            f"(id={employee_id}, sim={similarity:.4f})"
        )

    @staticmethod
    def _log(
        employee_id  : int,
        employee_name: str,
        event_type   : str,
        confidence   : float,
        camera_id    : str,
        now          : datetime,
        frame        : Optional[np.ndarray] = None,
    ) -> Optional[str]:
        """Save log locally and push to cloud API."""
        database.log_attendance(
            employee_id=employee_id,
            event_type=event_type,
            confidence=confidence,
            camera_id=camera_id,
            timestamp=now,
            frame=frame,
        )

        try:
            from cloud_sync import sync_attendance_to_cloud
            sync_attendance_to_cloud(
                employee_id=employee_id,
                event_type =event_type,
                confidence =confidence,
                camera_id  =camera_id,
                frame      =frame,
            )
        except Exception as sync_err:
            logger.warning(f"[CLOUD SYNC] Cloud post error: {sync_err}")

        return event_type
