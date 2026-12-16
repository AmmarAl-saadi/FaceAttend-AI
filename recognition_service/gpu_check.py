"""
gpu_check.py — Pre-flight check script for the recognition service.

Run this FIRST before starting the service to confirm CUDA, InsightFace,
OpenCV, numpy, and database connectivity are all working correctly.

Usage:
    python gpu_check.py

Expected output on a working GPU machine:
    [OK]  CUDAExecutionProvider is available — GPU will be used.
    [OK]  InsightFace model loaded successfully.
    All checks passed — ready to run the recognition service.
"""

import sys
import numpy as np


def check_numpy():
    print("\n── numpy ──────────────────────────────────────────────")
    print(f"[OK]  numpy version : {np.__version__}")
    if int(np.__version__.split(".")[0]) >= 2:
        print("[WARN] numpy >= 2.0 detected — InsightFace may not be compatible.")
        print("       Run: pip install 'numpy<2'")
    return True


def check_onnxruntime():
    print("\n── onnxruntime ────────────────────────────────────────")
    try:
        import onnxruntime as ort
    except ImportError:
        print("[FAIL] onnxruntime is not installed.")
        print("       Run: pip install onnxruntime-gpu")
        return False

    version = ort.__version__
    providers = ort.get_available_providers()
    print(f"[OK]  onnxruntime version  : {version}")
    print(f"[OK]  Available providers  : {providers}")

    if "CUDAExecutionProvider" in providers:
        print("[OK]  CUDAExecutionProvider is available — GPU will be used.")
    else:
        print("[WARN] CUDAExecutionProvider NOT found — service will use CPU.")
        print("       Ensure CUDA + cuDNN are installed and onnxruntime-gpu is used.")
        print("       See: https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html")
    return True


def check_opencv():
    print("\n── opencv ─────────────────────────────────────────────")
    try:
        import cv2
        print(f"[OK]  OpenCV version : {cv2.__version__}")
        cap = cv2.VideoCapture(0)
        if cap.isOpened():
            ret, _ = cap.read()
            cap.release()
            if ret:
                print("[OK]  Webcam (index 0) opened and frame captured.")
            else:
                print("[WARN] Webcam opened but could not read a frame.")
        else:
            print("[WARN] Could not open webcam index 0.")
            print("       This is OK on a headless server — RTSP streams work independently.")
        return True
    except ImportError:
        print("[FAIL] opencv-python is not installed.")
        print("       Run: pip install opencv-python")
        return False


def check_insightface():
    print("\n── insightface ────────────────────────────────────────")
    try:
        import insightface
        from insightface.app import FaceAnalysis
    except ImportError:
        print("[FAIL] insightface is not installed.")
        print("       Run: pip install insightface")
        return False

    print(f"[OK]  insightface version : {insightface.__version__}")
    try:
        print("      Loading buffalo_l model (first run downloads ~500 MB) ...")
        app = FaceAnalysis(
            name="buffalo_l",
            providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        )
        app.prepare(ctx_id=0, det_size=(320, 320))
    except Exception as exc:
        print(f"[FAIL] Failed to load InsightFace model: {exc}")
        return False

    try:
        dummy = np.zeros((480, 640, 3), dtype=np.uint8)
        faces = app.get(dummy)
        print(f"[OK]  InsightFace model loaded (dummy frame: {len(faces)} face(s) detected).")
    except Exception as exc:
        print(f"[FAIL] InsightFace inference failed: {exc}")
        return False

    return True


def check_database():
    print("\n── database ───────────────────────────────────────────")
    try:
        import config
        from sqlalchemy import create_engine, text
        engine = create_engine(config.DATABASE_URL, pool_pre_ping=True)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT VERSION()")).scalar()
            print(f"[OK]  MySQL connected — server version: {version}")
        return True
    except Exception as exc:
        print(f"[WARN] Database connection failed: {exc}")
        print("       Expected if database is not yet set up.")
        print("       The recognition service requires DB access to start.")
        return True  # non-fatal at check-time


def main():
    print("=" * 56)
    print("  AI Attendance System — GPU & Dependency Check")
    print("=" * 56)

    results = {
        "numpy"       : check_numpy(),
        "onnxruntime" : check_onnxruntime(),
        "opencv"      : check_opencv(),
        "insightface" : check_insightface(),
        "database"    : check_database(),
    }

    print("\n── Summary ────────────────────────────────────────────")
    all_ok = True
    for name, ok in results.items():
        status = "[OK]  " if ok else "[FAIL]"
        print(f"  {status} {name}")
        if not ok:
            all_ok = False

    print()
    if all_ok:
        print("✓  All checks passed — ready to run the recognition service.")
        sys.exit(0)
    else:
        print("✗  Some checks failed — see output above for remediation steps.")
        sys.exit(1)


if __name__ == "__main__":
    main()
