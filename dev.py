"""Run the app outside Home Assistant, with a local data folder and no IP check.

This file is not copied into the image, so dev mode cannot be enabled in Home Assistant.
Usage: python dev.py
       OLLAMA_URL=http://localhost:11434 python dev.py   Also reads tickets.
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "home_finance"))

from app.main import PORT, create_app  # noqa: E402
from app.tickets.model import Model  # noqa: E402

if __name__ == "__main__":
    url = os.environ.get("OLLAMA_URL")
    model = Model(url) if url else None
    create_app(ROOT / ".dev-data", allowed_ip=None, model=model).run("127.0.0.1", PORT, debug=True)
