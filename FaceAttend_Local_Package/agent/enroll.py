"""
enroll.py — Employee face enrollment CLI tool.

Usage:
    # Enroll a new employee from webcam (captures 3 photos)
    python enroll.py enroll --name "John Doe" --department "Engineering"

    # Enroll from image files
    python enroll.py enroll --name "Jane Smith" --images photo1.jpg photo2.jpg

    # Update an existing employee's face
    python enroll.py update --employee-id 5 --images new_photo.jpg

    # List all enrolled employees
    python enroll.py list
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from loguru import logger

sys.path.insert(0, str(Path(__file__).parent))

import config
import database
from detector import FaceDetector

# Minimal CLI logging (no file output)
logger.remove()
logger.add(sys.stdout, level="INFO",
           format="<level>{level:<8}</level> | {message}", colorize=True)


# ── Webcam capture ────────────────────────────────────────────
def capture_from_webcam_with_frames(detector: FaceDetector, num_photos: int = 3) -> tuple[list[np.ndarray], list[np.ndarray]]:
    source = config.VIDEO_SOURCE if isinstance(config.VIDEO_SOURCE, int) else 0
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        logger.error("Cannot open webcam. Try --images instead.")
        return [], []

    embeddings: list[np.ndarray] = []
    frames: list[np.ndarray] = []
    captured = 0
    print(f"\n  Position the employee's face and press SPACE to capture ({num_photos} photo(s) needed).")
    print("  Press Q to quit.\n")

    while captured < num_photos:
        ret, frame = cap.read()
        if not ret:
            break

        display = frame.copy()
        cv2.putText(display,
                    f"Photo {captured+1}/{num_photos} — SPACE to capture | Q to quit",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 100), 2)
        cv2.imshow("Enrollment", display)
        key = cv2.waitKey(1) & 0xFF

        if key in (ord("q"), 27):
            logger.info("Enrollment cancelled.")
            break

        if key == ord(" "):
            # Brief 3-2-1 countdown
            for i in range(3, 0, -1):
                ret2, f2 = cap.read()
                if ret2:
                    cv2.putText(f2, str(i), (frame.shape[1]//2 - 30, frame.shape[0]//2),
                                cv2.FONT_HERSHEY_SIMPLEX, 3, (0, 0, 255), 5)
                    cv2.imshow("Enrollment", f2)
                    cv2.waitKey(1000)

            ret3, cap_frame = cap.read()
            if not ret3:
                continue
            emb = _embed_frame(detector, cap_frame, f"webcam photo {captured+1}")
            if emb is not None:
                embeddings.append(emb)
                frames.append(cap_frame)
                captured += 1
                logger.info(f"✓ Photo {captured}/{num_photos} captured.")
            else:
                logger.warning("No face detected — try again.")

    cap.release()
    cv2.destroyAllWindows()
    return embeddings, frames


# ── Image file capture ────────────────────────────────────────
def capture_from_images(detector: FaceDetector, paths: list[str]) -> list[np.ndarray]:
    embeddings = []
    for p in paths:
        frame = cv2.imread(p)
        if frame is None:
            logger.warning(f"Cannot read image: {p}")
            continue
        emb = _embed_frame(detector, frame, p)
        if emb is not None:
            embeddings.append(emb)
            logger.info(f"✓ Face extracted from: {Path(p).name}")
    return embeddings


def _embed_frame(detector: FaceDetector, frame: np.ndarray, label: str) -> Optional[np.ndarray]:
    faces = detector.detect_and_embed(frame)
    if not faces:
        logger.warning(f"No face detected in {label}.")
        return None
    if len(faces) > 1:
        logger.warning(f"{len(faces)} faces in {label} — using highest detection score.")
    return max(faces, key=lambda f: f.det_score).embedding


# ── Average embeddings ────────────────────────────────────────
def average_embeddings(embeddings: list[np.ndarray]) -> np.ndarray:
    stacked = np.stack(embeddings, axis=0)
    mean    = np.mean(stacked, axis=0)
    norm    = np.linalg.norm(mean)
    return mean if norm == 0 else mean / norm


# ── List employees ────────────────────────────────────────────
def list_employees() -> None:
    from sqlalchemy import text
    try:
        with database.get_engine().connect() as conn:
            rows = conn.execute(
                text("SELECT id, full_name, department, is_active, created_at "
                     "FROM employees ORDER BY full_name")
            ).fetchall()
        if not rows:
            print("  (No employees enrolled yet)")
            return
        print(f"\n  {'ID':<6} {'Name':<30} {'Department':<20} {'Active':<8} Enrolled")
        print("  " + "-" * 78)
        for r in rows:
            print(f"  {r.id:<6} {r.full_name:<30} {(r.department or ''):<20} "
                  f"{'Yes' if r.is_active else 'No':<8} "
                  f"{r.created_at.strftime('%Y-%m-%d')}")
        print()
    except Exception as exc:
        logger.error(f"Failed to list employees: {exc}")


# ── Main enroll flow ──────────────────────────────────────────
def do_enroll(args: argparse.Namespace) -> None:
    detector = FaceDetector()
    args._captured_frame = None

    if args.images:
        embeddings = capture_from_images(detector, args.images)
        if args.images and Path(args.images[0]).exists():
            args._captured_frame = cv2.imread(args.images[0])
    else:
        n = getattr(args, "num_photos", 3)
        embeddings, frames = capture_from_webcam_with_frames(detector, num_photos=n)
        if frames:
            args._captured_frame = frames[0]

    if not embeddings:
        logger.error("No embeddings collected — enrollment aborted.")
        sys.exit(1)

    logger.info(f"Collected {len(embeddings)} embedding(s) — averaging ...")
    final = average_embeddings(embeddings)

    if getattr(args, "update", False):
        ok = database.update_employee_embedding(args.employee_id, final)
        if ok:
            logger.info(f"✓ Employee id={args.employee_id} face updated.")
            database.get_all_embeddings(force_refresh=True)
        else:
            logger.error("Failed to update embedding.")
            sys.exit(1)
    else:
        # Save photo to storage for UI display
        photo_rel_path = None
        if hasattr(args, '_captured_frame') and args._captured_frame is not None:
            try:
                storage_dir = Path(__file__).resolve().parent.parent / "dashboard" / "storage" / "app" / "public" / "photos"
                storage_dir.mkdir(parents=True, exist_ok=True)
                filename = f"employee_{int(time.time())}.jpg"
                save_file = storage_dir / filename
                cv2.imwrite(str(save_file), args._captured_frame)
                photo_rel_path = f"photos/{filename}"
            except Exception as exc:
                logger.warning(f"Could not save photo preview: {exc}")

        emp_id = database.create_employee(
            full_name=args.name,
            face_embedding=final,
            department=getattr(args, "department", None),
            photo_path=photo_rel_path,
        )
        if emp_id:
            logger.info(f"✓ Enrolled! id={emp_id} name='{args.name}'")
            database.get_all_embeddings(force_refresh=True)
        else:
            logger.error("Failed to create employee record.")
            sys.exit(1)


# ── CLI ───────────────────────────────────────────────────────
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Face enrollment tool", epilog=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command")

    e = sub.add_parser("enroll", help="Enroll a new employee")
    e.add_argument("--name",       required=True)
    e.add_argument("--department", default=None)
    e.add_argument("--images",     nargs="+", help="Photo file paths (omit to use webcam)")
    e.add_argument("--num-photos", type=int, default=3, dest="num_photos")

    u = sub.add_parser("update", help="Update an existing employee's face")
    u.add_argument("--employee-id", type=int, required=True, dest="employee_id")
    u.add_argument("--images",      nargs="+")
    u.add_argument("--num-photos",  type=int, default=3, dest="num_photos")

    sub.add_parser("list", help="List all enrolled employees")
    return p


def main() -> None:
    parser = build_parser()
    args   = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(0)

    if not database.test_connection():
        logger.error("Cannot connect to database. Check your .env file.")
        sys.exit(1)

    if args.command == "list":
        list_employees()
    elif args.command == "enroll":
        args.update = False
        do_enroll(args)
    elif args.command == "update":
        args.update = True
        do_enroll(args)


if __name__ == "__main__":
    main()
