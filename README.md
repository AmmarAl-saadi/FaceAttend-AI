# FaceAttend AI — Standalone On-Premise Biometric Attendance & VIP Appliance

[![Interactive Online Demo](https://img.shields.io/badge/Interactive%20Demo-Try%20Online-10B981?style=for-the-badge)](https://ammaral-saadi.github.io/Portfolio/demos/faceattend)
[![Portfolio Case Study](https://img.shields.io/badge/Architecture-Case%20Study-0F172A?style=for-the-badge)](https://ammaral-saadi.github.io/Portfolio/projects/faceattend-ai-biometric-appliance)
[![Laravel](https://img.shields.io/badge/Laravel-11.x-FF2D20?style=for-the-badge&logo=laravel&logoColor=white)](https://laravel.com)
[![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![InsightFace](https://img.shields.io/badge/InsightFace-ArcFace%20512d-0EA5E9?style=for-the-badge)](https://github.com/deepinsight/insightface)
[![SQLite](https://img.shields.io/badge/SQLite-Local%20Appliance-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://sqlite.org)

> **Live Interactive Online Demo:** [https://ammaral-saadi.github.io/Portfolio/demos/faceattend](https://ammaral-saadi.github.io/Portfolio/demos/faceattend)  
> **Architecture Case Study:** [https://ammaral-saadi.github.io/Portfolio/projects/faceattend-ai-biometric-appliance](https://ammaral-saadi.github.io/Portfolio/projects/faceattend-ai-biometric-appliance)

**FaceAttend AI** is a **100% standalone, offline on-premise biometric appliance** engineered to run 24/7 on a local Windows PC with zero cloud dependencies, zero recurring fees, and `<50ms` facial matching over live dual-RTSP CCTV feeds.

It operates seamlessly across two enterprise modes:
1. **Corporate HR & Time Attendance:** Automatic check-in/check-out via Entrance/Exit RTSP cameras, shift schedules, grace periods, leave requests, overtime calculation, and audit-ready PDF payroll reports.
2. **VIP Hospitality & Reception:** Real-time VIP arrival detection, instant reception chime & greeting banner, dietary/seating preferences, visit chronology with HD face crops, and unknown-face clustering.

---

## System Architecture

```mermaid
flowchart LR
    A[Dual RTSP IP Cameras<br/>Entrance & Exit Feeds] --> B[Python Vision Agent :8765<br/>SCRFD + ArcFace 512-d]
    B --> C[(Shared Local SQLite<br/>Embeddings · Shifts · Logs)]
    D[Laravel 11 Console :8000<br/>HR Payroll & VIP Reception] <--> C
    D -. Local HTTP Heartbeat .-> B
```

## Key Engineering Highlights

- **Zero-Cloud Data Sovereignty:** Facial 512-d embeddings and attendance records stay exclusively inside the local SQLite database.
- **Sub-50ms Edge Recognition:** Multi-threaded OpenCV RTSP capture paired with InsightFace (`Buffalo_L` SCRFD + ArcFace) cosine similarity matching.
- **Purpose-Built Appliance Architecture:** Migrated from Node/React to pure Laravel 11 + Blade + SQLite to eliminate Node runtime overhead on reception workstations.
- **1-Click Windows Deployment:** Includes automated installer scripts (`install_system.bat`), Windows Firewall configuration, and silent zero-terminal background service startup.
- **Camera Distance Tuning:** Calibrated presets for both `1–2m` reception desk cameras and `3–6m` ceiling-mounted IP cameras.

## Quick Start

### Prerequisites
- PHP 8.2+ & Composer
- Python 3.11+ (`insightface`, `onnxruntime`, `opencv-python`, `numpy`)
- Any standard RTSP IP camera (Hikvision, Dahua, Uniview, etc.) or USB webcam

### 1. Clone Repository
```bash
git clone https://github.com/AmmarAl-saadi/FaceAttend-AI.git
cd FaceAttend-AI
```

### 2. Set Up Vision Agent (`recognition_service/`)
```bash
cd recognition_service
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

### 3. Launch Management Console
Follow the appliance setup docs in `deployment/` or run `install_system.bat` on Windows to initialize the SQLite schema, firewall rules, and local management console on `http://127.0.0.1:8000`.

---

## License & Copyright

**Copyright © 2026 Ammar Al-Saadi.** All rights reserved. See [LICENSE](./LICENSE).  
[Portfolio & Live Demos](https://ammaral-saadi.github.io/Portfolio) · [LinkedIn](https://www.linkedin.com/in/ammar-al-saadi) · [GitHub](https://github.com/AmmarAl-saadi) · ammar.bzns@outlook.com
