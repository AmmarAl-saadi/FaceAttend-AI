#!/bin/bash
# FaceAttend AI Agent — Linux / Ubuntu Smart Installer
# Run: bash install_agent.sh

echo "============================================================"
echo "  FaceAttend AI Attendance Agent — Linux Installer"
echo "============================================================"

# 1. Install Python & system dependencies if missing
if ! command -v python3 &> /dev/null; then
    echo "[!] Installing Python 3 and dependencies..."
    sudo apt-get update
    sudo apt-get install -y python3 python3-pip python3-venv ffmpeg libsm6 libxext6
fi

# 2. Virtual environment setup
if [ ! -d "venv" ]; then
    echo "[1/3] Creating Python virtual environment..."
    python3 -m venv venv
fi

source venv/bin/activate

echo "[2/3] Installing AI dependencies..."
pip install -r requirements.txt --quiet

echo "[3/3] Setting up systemd auto-start background service..."
SERVICE_FILE="/etc/systemd/system/faceattend-agent.service"

sudo bash -c "cat <<EOF > $SERVICE_FILE
[Unit]
Description=FaceAttend AI Recognition Agent
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$(pwd)
ExecStart=$(pwd)/venv/bin/python $(pwd)/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF"

sudo systemctl daemon-reload
sudo systemctl enable faceattend-agent.service
sudo systemctl start faceattend-agent.service

echo "============================================================"
echo "  SETUP COMPLETE!"
echo "  - Linux systemd background service faceattend-agent is ACTIVE"
echo "============================================================"
