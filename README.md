# mahyrAI

Hybrid QA Automation & AI Harness Platform.

## Quick Start (Ubuntu)
```bash
sudo apt update && sudo apt install -y python3 python3-venv ffmpeg
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium chrome
sudo .venv/bin/playwright install-deps
.venv/bin/python -m uvicorn dashboard.app:app --host 0.0.0.0 --port 8000
```
