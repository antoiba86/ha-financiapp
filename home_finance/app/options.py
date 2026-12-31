"""Options that the user writes in Home Assistant."""

import json
import logging
from pathlib import Path

MIN_TOKEN_LENGTH = 20


def read_intake_token(path: Path) -> str | None:
    """Return the token of the file intake. None means that the intake is off."""
    try:
        options = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    token = str(options.get("intake_token") or "").strip()
    if token and len(token) < MIN_TOKEN_LENGTH:
        logging.warning(
            "The intake is off: intake_token needs at least %s characters", MIN_TOKEN_LENGTH
        )
        return None
    return token or None
