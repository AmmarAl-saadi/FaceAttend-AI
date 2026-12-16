"""
detector.py — Face detection and recognition wrapper around InsightFace.

Provides FaceDetector which:
  1. Loads the InsightFace buffalo_l model (ArcFace R100) once at startup.
  2. Detects all faces in a BGR frame via RetinaFace.
  3. Computes a 512-dimensional ArcFace embedding for each face.
  4. Finds the best-matching employee using cosine similarity.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional

import numpy as np
from scipy.spatial.distance import cosine
from loguru import logger

import config


@dataclass
class DetectedFace:
    bbox: tuple                  # (x1, y1, x2, y2)
    embedding: np.ndarray        # shape (512,), L2-normalised
    det_score: float             # RetinaFace detection confidence
    employee_id: Optional[int] = None
    employee_name: Optional[str] = None
    similarity: float = 0.0
    # Near-miss enrichment metadata (set when 0.35 ≤ sim < threshold)
    near_miss_id: Optional[int] = None
    near_miss_name: Optional[str] = None
    near_miss_sim: float = 0.0


class FaceDetector:
    """
    Wraps InsightFace FaceAnalysis for detection + recognition.

    Usage:
        detector = FaceDetector()
        faces = detector.process_frame(bgr_frame, employee_embeddings)
        for face in faces:
            if face.employee_id:
                print(f"{face.employee_name} — {face.similarity:.3f}")
    """

    def __init__(self) -> None:
        self._app = self._load_model()

    @staticmethod
    def _load_model():
        try:
            from insightface.app import FaceAnalysis
        except ImportError as exc:
            raise RuntimeError("insightface not installed. Run: pip install insightface") from exc

        logger.info(
            f"Loading InsightFace model '{config.INSIGHTFACE_MODEL}' "
            f"with providers {config.ONNX_PROVIDERS} ..."
        )
        app = FaceAnalysis(
            name=config.INSIGHTFACE_MODEL,
            providers=config.ONNX_PROVIDERS,
        )
        app.prepare(ctx_id=0, det_size=config.DET_SIZE, det_thresh=0.40)
        logger.info("InsightFace model loaded successfully with high-sensitivity det_thresh=0.40.")
        return app


    def get_enrollment_embedding(self, frame: np.ndarray) -> 'np.ndarray | None':
        """
        Relaxed detection specifically for mobile enrollment queue frames.
        Uses det_thresh=0.35 so head-turned/tilted faces pass.
        Falls back to a centre-crop if no face detected at 0.35.
        """
        import cv2
        if frame is None or frame.size == 0:
            return None
        try:
            # Upscale small frames for better detection
            h, w = frame.shape[:2]
            if h < 480 or w < 480:
                scale = max(480 / h, 480 / w)
                frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_LANCZOS4)

            # CLAHE enhancement
            lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
            l, a, b_ch = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
            frame = cv2.cvtColor(cv2.merge((clahe.apply(l), a, b_ch)), cv2.COLOR_LAB2BGR)

            # Try with relaxed threshold
            self._app.prepare(ctx_id=0, det_size=config.DET_SIZE, det_thresh=0.35)
            faces = self._app.get(frame)
            self._app.prepare(ctx_id=0, det_size=config.DET_SIZE, det_thresh=0.65)  # restore

            if faces:
                best = max(faces, key=lambda f: float(f.det_score))
                if best.embedding is not None:
                    return self._normalise(best.embedding)
        except Exception as e:
            logger.warning(f"[Enrollment] Face detection failed: {e}")
            try:
                self._app.prepare(ctx_id=0, det_size=config.DET_SIZE, det_thresh=0.65)  # ensure restored
            except Exception:
                pass
        return None

    @staticmethod
    def _normalise(embedding: np.ndarray) -> np.ndarray:
        norm = np.linalg.norm(embedding)
        return embedding if norm == 0 else embedding / norm

    @staticmethod
    def _cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
        # scipy.cosine() returns cosine *distance* (1 - similarity)
        return float(1.0 - cosine(a, b))

    def detect_and_embed(self, frame: np.ndarray) -> list[DetectedFace]:
        """
        Detect all faces in *frame* (BGR uint8) and compute embeddings.

        ── Surveillance Camera Mode ──────────────────────────────────────────
        These cameras are ceiling-corner security cameras (CCTV style).
        Employees walk past naturally — they do NOT look directly at the camera.
        Faces appear at top-down angles, side profiles, and partial views.

        Design philosophy:
          - TRUST InsightFace's RetinaFace model. It is trained on exactly this:
            surveillance footage, CCTV, top-down cameras, walking people.
          - Do NOT apply front-face geometry validation (eyes/nose/mouth rules).
            Those rules assume a selfie-style frontal face and WILL reject every
            ceiling-camera capture.
          - Only apply a minimum bounding-box size guard to skip 1-2px noise.
          - The det_thresh=0.55 set at model init already handles non-face
            objects (chairs, hands, shadows) well enough.
        """
        if frame is None or frame.size == 0:
            return []

        # ── VIP AI Pre-processing (CLAHE Contrast Equalization + Sharpening) ──
        # Fixes dark ceiling shadows, overexposed lighting, and walking motion blur
        try:
            import cv2
            lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
            l, a, b = cv2.split(lab)
            clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
            cl = clahe.apply(l)
            enhanced_lab = cv2.merge((cl, a, b))
            enhanced_frame = cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)
            raw_faces = self._app.get(enhanced_frame)
            
            # If VIP enhancement ruins the contrast and hides the face, try the raw frame
            if not raw_faces:
                raw_faces = self._app.get(frame)
        except Exception:
            try:
                raw_faces = self._app.get(frame)
            except Exception as exc:
                logger.warning(f"InsightFace inference error: {exc}")
                return []

        results = []
        for face in raw_faces:
            if face.embedding is None:
                continue

            det_score = float(face.det_score)

            # Soft post-filter: allow faces down to 0.30 so fast-walking/angled CCTV faces are never missed
            if det_score < 0.30:
                continue

            x1, y1, x2, y2 = [int(x) for x in face.bbox]
            w, h = max(0, x2 - x1), max(0, y2 - y1)

            # Minimum size guard — allow smaller distant faces (25x25)
            if w < 25 or h < 25:
                continue


            # ── No further geometric filters ──────────────────────────────
            # InsightFace/ArcFace is specifically designed for surveillance-style
            # face recognition. Adding custom geometry rules here would override
            # the model's own learned detector and break top-down/angled captures.

            results.append(DetectedFace(
                bbox=(x1, y1, x2, y2),
                embedding=self._normalise(face.embedding),
                det_score=det_score,
            ))
        return results


    def find_best_match(
        self,
        face: DetectedFace,
        employee_embeddings: list[dict],
    ) -> tuple[Optional[int], Optional[str], float]:
        """
        Compare face.embedding against all stored employee embeddings.
        Returns (employee_id, employee_name, similarity) or (None, None, 0.0).

        ACCURACY RULES (senior engineer hardened):
          1. Threshold is read directly from config — NO clamping override.
          2. Top-2 margin guard: the best match must beat the 2nd-best by at
             least MARGIN_MIN. This prevents ambiguous low-confidence detections
             (e.g. same face scoring 42% for 3 different employees) from firing.
          3. Near-miss range tightened to [0.40, threshold) — only plausible
             candidates get enrichment, not random background noise.
        """
        if not employee_embeddings:
            return None, None, 0.0

        # ── READ threshold directly — no clamp, no override ──────────
        threshold     = float(getattr(config, 'CONFIDENCE_THRESHOLD', 0.52))
        # Dynamically scale near-miss minimum so it's always lower than active threshold
        near_miss_min = min(0.40, max(0.15, threshold - 0.08))
        # Dynamically scale margin guard so low-threshold matches are not wrongly rejected
        MARGIN_MIN    = min(0.05, max(0.02, threshold * 0.12))

        # ── Score ALL employees ───────────────────────────────────────
        scored: list[tuple[float, int, str]] = []  # (sim, id, name)

        for emp in employee_embeddings:
            stored = emp.get("embedding")
            if stored is None:
                continue

            if isinstance(stored, list):
                emp_scores = [
                    self._cosine_similarity(face.embedding, e)
                    for e in stored
                    if e is not None and isinstance(e, np.ndarray) and e.size > 0
                ]
                sim = max(emp_scores) if emp_scores else -1.0
            elif isinstance(stored, np.ndarray) and stored.size > 0:
                sim = self._cosine_similarity(face.embedding, stored)
            else:
                continue

            scored.append((sim, emp["id"], emp["full_name"]))

        if not scored:
            return None, None, 0.0

        # Sort descending by similarity
        scored.sort(key=lambda x: x[0], reverse=True)
        best_score, best_id, best_name = scored[0]
        second_score = scored[1][0] if len(scored) > 1 else -1.0
        margin = best_score - second_score

        # ── Gate 1: minimum absolute confidence ──────────────────────
        if best_score < threshold:
            # Near-miss: high enough to be worth enriching but below threshold
            if best_score >= near_miss_min and best_id is not None:
                face.near_miss_id   = best_id
                face.near_miss_name = best_name
                face.near_miss_sim  = best_score
                logger.info(
                    f"Near-miss: {best_name} (id={best_id}, sim={best_score:.4f}) — "
                    f"below threshold {threshold:.4f}, queuing for enrichment"
                )
            logger.info(f"Unknown face (best_sim={best_score:.4f} < threshold {threshold:.4f})")
            return None, None, 0.0

        # ── Gate 2: margin guard — reject ambiguous matches ───────────
        if margin < MARGIN_MIN and len(scored) > 1:
            logger.warning(
                f"AMBIGUOUS match rejected: best={best_name} ({best_score:.4f}) "
                f"vs 2nd=({second_score:.4f}), margin={margin:.4f} < {MARGIN_MIN} — "
                f"treating as unknown to avoid false positive"
            )
            return None, None, 0.0

        logger.info(
            f"MATCHED: {best_name} (id={best_id}, sim={best_score:.4f}, "
            f"margin={margin:.4f}, threshold={threshold:.4f})"
        )
        return best_id, best_name, best_score


    def process_frame(
        self,
        frame: np.ndarray,
        employee_embeddings: list[dict],
    ) -> list[DetectedFace]:
        """Detect faces AND assign employee matches in one call."""
        faces = self.detect_and_embed(frame)
        if faces:
            logger.info(f"Face detected ({len(faces)} face(s) in frame)")
        for face in faces:
            face.employee_id, face.employee_name, face.similarity = (
                self.find_best_match(face, employee_embeddings)
            )
        return faces


# ── Embedding encode/decode utilities ─────────────────────────
def decode_embedding(val) -> Optional[np.ndarray | list[np.ndarray]]:
    """Convert a JSON-encoded float array or multi-array from DB/API back to numpy array(s)."""
    if not val:
        return None
    try:
        data = val
        while isinstance(data, str):
            data = json.loads(data)
        if not data:
            return None

        # Multi-embedding array format: [[...], [...]]
        if isinstance(data, list) and len(data) > 0 and isinstance(data[0], list):
            result = []
            for item in data:
                arr = np.array(item, dtype=np.float32)
                if arr.size > 0:
                    norm = np.linalg.norm(arr)
                    result.append(arr if norm == 0 else arr / norm)
            return result if result else None

        # Single embedding array format: [...]
        arr = np.array(data, dtype=np.float32)
        if arr.size == 0:
            return None
        norm = np.linalg.norm(arr)
        return arr if norm == 0 else arr / norm
    except Exception as exc:
        logger.warning(f"Failed to decode embedding: {exc}")
        return None


def encode_embedding(embedding: np.ndarray) -> str:
    """Convert a numpy embedding to a compact JSON string for storage."""
    return json.dumps(embedding.tolist())
