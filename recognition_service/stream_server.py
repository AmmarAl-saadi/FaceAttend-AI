"""
stream_server.py — Lightweight MJPEG video frame generator for Laravel dashboard.

Accepts channel parameter (e.g. sys.argv[1] = '4' or '2') and streams JPEG frames.
"""

import sys
import time
from pathlib import Path

import cv2

sys.path.insert(0, str(Path(__file__).parent))

import config

import os
os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"

def main():
    channel = sys.argv[1] if len(sys.argv) > 1 else "4"
    if channel == "2":
        source = config.VIDEO_SOURCE_CHECKOUT or "rtsp://admin:112233aa@192.168.0.102:554/cam/realmonitor?channel=2&subtype=0"
    else:
        source = config.VIDEO_SOURCE_CHECKIN or "rtsp://admin:112233aa@192.168.0.102:554/cam/realmonitor?channel=4&subtype=0"

    cap = None
    for attempt in range(5):
        cap = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
        if cap.isOpened():
            break
        time.sleep(0.3)

    if cap is None or not cap.isOpened():
        sys.exit(1)

    while True:
        ret, frame = cap.read()
        if not ret:
            time.sleep(0.1)
            continue

        resized = cv2.resize(frame, (640, 360))
        ret2, jpeg = cv2.imencode('.jpg', resized, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
        if not ret2:
            continue

        bytes_data = jpeg.tobytes()
        header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(bytes_data)}\r\n\r\n".encode('ascii')

        try:
            sys.stdout.buffer.write(header)
            sys.stdout.buffer.write(bytes_data)
            sys.stdout.buffer.write(b"\r\n")
            sys.stdout.buffer.flush()
        except (BrokenPipeError, IOError):
            break

        time.sleep(0.04)

    cap.release()

if __name__ == "__main__":
    main()
