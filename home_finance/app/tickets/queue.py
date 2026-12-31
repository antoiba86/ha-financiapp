"""Read the tickets in the background, one at a time."""

import logging
import sqlite3
import threading
from pathlib import Path
from typing import Protocol

from .. import dates, db
from ..imports import original_file
from . import store
from .model import BadAnswerError, UnavailableError
from .photos import PhotoError, open_photo, read_pdf, to_jpeg
from .reading import Ticket, list_problems, read_answer

UNREADABLE = "No hemos podido leer este ticket."
UNEXPECTED = "No hemos podido leer el ticket. Consulta el registro de la aplicación."
# After an unexpected fault of the queue itself.
FAULT_SECONDS = 60


class Reader(Protocol):
    @property
    def name(self) -> str: ...

    def read(self, source: str | bytes) -> str: ...


class TicketReader:
    def __init__(self, database: Path, files: Path, model: Reader | None) -> None:
        self._database = database
        self._files = files
        self._model = model
        self._new = threading.Event()

    @property
    def is_on(self) -> bool:
        return self._model is not None

    def start(self) -> None:
        """Read in the background. Without a model, the tickets wait for the user."""
        connection = db.connect(self._database)
        try:
            store.requeue_interrupted(connection)
        finally:
            connection.close()
        if self.is_on:
            threading.Thread(target=self._run, name="ticket-reader", daemon=True).start()

    def wake(self) -> None:
        self._new.set()

    def _run(self) -> None:
        while True:
            self._new.clear()
            try:
                seconds = self.read_due()
            except Exception:
                logging.exception("The queue of tickets failed")
                seconds = FAULT_SECONDS
            self._new.wait(seconds)

    def read_due(self) -> float | None:
        """Read every ticket that is due. Return the seconds until the next one."""
        connection = db.connect(self._database)
        try:
            while self._model and (ticket := store.take_next(connection)) is not None:
                self._read(connection, self._model, ticket)
            return store.seconds_to_next(connection)
        finally:
            connection.close()

    def _read(self, connection: sqlite3.Connection, model: Reader, ticket: sqlite3.Row) -> None:
        ticket_id = ticket["id"]
        try:
            data = original_file(
                self._files, ticket["file_sha256"], ticket["file_kind"]
            ).read_bytes()
            found = read_best(model, data, ticket["file_kind"], ticket["turn"])
        except UnavailableError as error:
            logging.warning("Ticket %s waits: %s", ticket_id, error)
            store.wait_for_model(connection, ticket, str(error))
        except PhotoError as error:
            store.fail(connection, ticket_id, str(error))
        except Exception:
            logging.exception("Could not read ticket %s", ticket_id)
            store.fail(connection, ticket_id, UNEXPECTED)
        else:
            if found is None:
                logging.info("Ticket %s: failed", ticket_id)
                store.fail(connection, ticket_id, UNREADABLE)
                return
            turn, answer, result = found
            status = "needs_review" if list_problems(result, dates.today()) else "confirmed"
            logging.info("Ticket %s: %s", ticket_id, status)
            store.save_reading(
                connection, ticket_id, result, status, turn=turn, model=model.name, answer=answer
            )


def read_best(
    model: Reader, data: bytes, kind: str, turn: int | None
) -> tuple[int, str, Ticket] | None:
    """Return the turn of the photo, the answer and the ticket, or None if no answer is of use.

    A ticket is taller than wide, so a wide photo is probably on its side. On the wrong side the
    model finds no total and no date, and it can need minutes. So the first good side is enough.
    """
    source = read_pdf(data) if kind == "pdf" else open_photo(data)
    if isinstance(source, str):
        turns = [0]
    elif turn is not None:
        turns = [turn]
    else:
        turns = [270, 90, 0] if source.width > source.height else [0]
    best: tuple[int, str, Ticket] | None = None
    fewest = 0
    for degrees in turns:
        try:
            answer = model.read(source if isinstance(source, str) else to_jpeg(source, degrees))
            ticket = read_answer(answer)
        except BadAnswerError as error:
            logging.warning("The model gave no ticket: %s", error)
            continue
        problems = len(list_problems(ticket, dates.today()))
        if best is None or problems < fewest:
            best, fewest = (degrees, answer, ticket), problems
        if ticket.total_cents is not None and ticket.purchased_on is not None:
            break
    return best
