"""The addresses where a Home Assistant automation sends an extract or a ticket."""

import base64
import binascii
import hmac
from dataclasses import asdict, dataclass
from typing import Any

from flask import Flask, abort, current_app, request

from . import dates, imports
from .context import get_db, get_files, get_reader, get_ticket_reader
from .import_routes import MAX_FILENAME_LENGTH
from .intake import Outcome
from .money import format_amount
from .tickets import store
from .tickets.data import DataError, as_file, has_data, read_data
from .tickets.photos import PhotoError, file_kind, open_photo
from .tickets.reading import Ticket, list_problems

# rest_command waits 10 seconds by default. A short wait also keeps the pages quick.
WAIT_SECONDS = 8

# check_request lets Home Assistant reach these pages only.
ENDPOINTS = ("intake_extract", "intake_ticket")
WRONG_TOKEN = "El token no es correcto."  # noqa: S105

Answer = tuple[dict[str, str | int | None], int]


@dataclass(frozen=True)
class TicketOutcome:
    """status: saved, needs_review, reading, waiting, repeated or failed."""

    status: str
    message: str
    ticket: int | None = None


def register(app: Flask) -> None:
    app.post("/api/intake/extract")(intake_extract)
    app.post("/api/intake/ticket")(intake_ticket)


def answer(outcome: Outcome | TicketOutcome, code: int = 200) -> Answer:
    return asdict(outcome), code


def is_allowed() -> bool:
    """Check the token of the request. Without a token in the options, these pages do not exist."""
    token: str | None = current_app.config["INTAKE_TOKEN"]
    if not token:
        abort(404)
    given = request.headers.get("X-Intake-Token", "")
    return hmac.compare_digest(given.encode(), token.encode())


def intake_extract() -> Answer:
    """Import a file."""
    if not is_allowed():
        return answer(Outcome("failed", WRONG_TOKEN), 401)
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
    if not isinstance(filename, str) or not filename.strip():
        return None
    data = decode(content)
    return (filename.strip()[-MAX_FILENAME_LENGTH:], data) if data else None


def decode(content: object) -> bytes | None:
    """Return the bytes of a base64 text, or None if it is not one."""
    if not isinstance(content, str):
        return None
    try:
        # Some programs break base64 into lines.
        return base64.b64decode("".join(content.split()), validate=True) or None
    except binascii.Error, ValueError:
        return None


def intake_ticket() -> Answer:
    """Add a ticket: its photo, its data, or both."""
    if not is_allowed():
        return answer(TicketOutcome("failed", WRONG_TOKEN), 401)
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict) or not (has_data(body) or "content" in body):
        return answer(TicketOutcome("failed", "Falta la foto o los datos del ticket."), 400)
    try:
        return answer(add_ticket(body))
    except (DataError, PhotoError) as error:
        return answer(TicketOutcome("failed", str(error)), 400)


def add_ticket(body: dict[str, Any]) -> TicketOutcome:
    ticket, unread = read_data(body) if has_data(body) else (None, [])
    if "content" in body:
        data = decode(body["content"])
        if data is None:
            raise DataError("«content» no está en base64.")
        kind = file_kind(data)
        if kind != "pdf":
            open_photo(data)
    else:
        data, kind = as_file(body), "json"
    connection = get_db()
    if ticket is None:
        ticket_id = store.add_ticket(connection, get_files(), data, kind)
        get_ticket_reader().wake()
    else:
        problems = list_problems(ticket, dates.today())
        problems += [f"No entendemos «{name}»." for name in unread]
        known = ticket, "needs_review" if problems else "confirmed"
        ticket_id = store.add_ticket(connection, get_files(), data, kind, known)
    if ticket_id is None:
        message = "Ya tenías este ticket."
        return TicketOutcome("repeated", message, store.find_by_file(connection, data))
    if ticket is None:
        if get_ticket_reader().is_on:
            message = "Ticket recibido. Verás el resultado en Tickets."
            return TicketOutcome("reading", message, ticket_id)
        message = "Ticket recibido. Escribe sus datos en Tickets."
        return TicketOutcome("waiting", message, ticket_id)
    if problems:
        message = f"{describe(ticket)}: revísalo en Tickets. {' '.join(problems)}"
        return TicketOutcome("needs_review", message, ticket_id)
    return TicketOutcome("saved", f"{describe(ticket)}: guardado.", ticket_id)


def describe(ticket: Ticket) -> str:
    """Return the shop and the total, or as much as the ticket has."""
    total = None if ticket.total_cents is None else format_amount(ticket.total_cents)
    return ", ".join(part for part in (ticket.merchant, total) if part) or "Ticket"
