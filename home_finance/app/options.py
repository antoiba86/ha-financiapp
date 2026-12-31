"""Options that the user writes in Home Assistant."""

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from .tickets.model import DEFAULT_MODEL, Model

MIN_TOKEN_LENGTH = 20


@dataclass(frozen=True)
class Options:
    """None means that the intake, or the reading of tickets, is off."""

    intake_token: str | None = None
    model: Model | None = None
    sensors: bool = False


def read_options(path: Path) -> Options:
    try:
        options = json.loads(path.read_text())
    except FileNotFoundError:
        return Options()
    token = str(options.get("intake_token") or "").strip()
    if token and len(token) < MIN_TOKEN_LENGTH:
        logging.warning(
            "The intake is off: intake_token needs at least %s characters", MIN_TOKEN_LENGTH
        )
        token = ""
    url = str(options.get("ollama_url") or "").strip().rstrip("/")
    name = str(options.get("vision_model") or "").strip() or DEFAULT_MODEL
    return Options(token or None, Model(url, name) if url else None, options.get("sensors") is True)
