"""Run the app outside Home Assistant, with a local data folder and no IP check.

This file is not copied into the image, so dev mode cannot be enabled in Home Assistant.
Usage: python dev.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "home_finance"))

from app.main import PORT, create_app  # noqa: E402

if __name__ == "__main__":
    create_app(ROOT / ".dev-data", allowed_ip=None).run("127.0.0.1", PORT, debug=True)
