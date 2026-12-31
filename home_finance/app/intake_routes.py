"""The address where a Home Assistant automation sends an extract."""

import base64
import binascii
import hmac
from dataclasses import asdict

from flask import Flask, abort, current_app, request

from . import imports
from .context import get_db, get_reader
from .import_routes import MAX_FILENAME_LENGTH
from .intake import Outcome

# rest_command waits 10 seconds by default. A short wait also keeps the pages quick.
WAIT_SECONDS = 8

Answer = tuple[dict[str, str | int | None], int]


def register(app: Flask) -> None:
    app.post("/api/intake/extract")(intake_extract)


def answer(outcome: Outcome, code: int = 200) -> Answer:
    return asdict(outcome), code


def intake_extract() -> Answer:
    """Import a file. Without a token in the options, this page does not exist."""
    token: str | None = current_app.config["INTAKE_TOKEN"]
    if not token:
        abort(404)
    given = request.headers.get("X-Intake-Token", "")
    if not hmac.compare_digest(given.encode(), token.encode()):
        return answer(Outcome("failed", "El token no es correcto."), 401)
    file = read_file(request.get_json(force=True, silent=True))
    if file is None:
        return answer(Outcome("failed", "Falta el archivo o no está en base64."), 400)
    filename, data = file
    draft_id = imports.create_draft(get_db(), None, filename, data)
    reader = get_reader()
    reader.wake()
    outcome = reader.outcome(draft_id, WAIT_SECONDS)
    if outcome is None:
        message = f"Leyendo «{filename}». Verás el resultado en Importar."
        return answer(Outcome("reading", message))
    return answer(outcome)


def read_file(body: object) -> tuple[str, bytes] | None:
    """Return the name and the bytes of the file, or None if something is missing."""
    if not isinstance(body, dict):
        return None
    filename, content = body.get("filename"), body.get("content")
    if not isinstance(filename, str) or not isinstance(content, str) or not filename.strip():
        return None
    try:
        # Some programs break base64 into lines.
        data = base64.b64decode("".join(content.split()), validate=True)
    except binascii.Error, ValueError:
        return None
    return (filename.strip()[-MAX_FILENAME_LENGTH:], data) if data else None
