"""Pages of the tickets: upload, list, photo and review."""

import sqlite3
from datetime import date

from flask import Flask, abort, redirect, render_template, request, url_for
from werkzeug.wrappers import Response

from . import dates, matching
from .context import get_db, get_files, get_ticket_reader
from .imports import original_file
from .money import AmountError, parse_typed_amount
from .tickets import store
from .tickets.photos import PhotoError, file_kind, open_photo, to_jpeg
from .tickets.reading import MAX_ITEMS, MAX_NAME_LENGTH, PAYMENTS, Item, Ticket, list_problems

EMPTY_ROWS = 3
# "json" is a ticket that a program sent as data.
WITHOUT_PHOTO = ("pdf", "json")
PAYMENT_NAMES = {"card": "Tarjeta", "cash": "Efectivo", "other": "Otra forma"}
UNIT_NAMES = {"ud": "", "kg": " kg", "l": " l"}

# The key is also the place of the group on the page.
GROUPS = {
    "revisar": "Por revisar",
    "cargos": "Por unir a su cargo",
    "cola": "En cola",
    "pendientes": "Pendientes del banco",
    "guardados": "Guardados",
}

Page = str | tuple[str, int] | Response


def register(app: Flask) -> None:
    app.get("/tickets")(tickets)
    app.post("/tickets")(upload_tickets)
    app.get("/tickets/<int:ticket_id>")(ticket_detail)
    app.post("/tickets/<int:ticket_id>")(save_ticket)
    app.get("/tickets/<int:ticket_id>/status")(ticket_status)
    app.get("/tickets/<int:ticket_id>/photo")(ticket_photo)
    app.get("/tickets/<int:ticket_id>/file")(ticket_file)
    app.post("/tickets/<int:ticket_id>/charge")(answer_charge)
    app.post("/tickets/<int:ticket_id>/read")(read_ticket)
    app.post("/tickets/<int:ticket_id>/delete")(delete_ticket)


def ticket_label(row: sqlite3.Row) -> str:
    """Say in a few words what happens with a ticket."""
    if row["status"] == "queued" and not get_ticket_reader().is_on:
        return "Sin leer"
    if row["status"] == "queued" and row["failures"]:
        return f"En espera. {row['error']} Lo intentaremos otra vez."
    return {
        "queued": "En cola",
        "processing": "Leyendo…",
        "needs_review": "Por revisar",
        "confirmed": "Guardado",
        "failed": "No se ha podido leer",
    }[str(row["status"])]


def ticket_group(status: str, state: matching.State | None) -> str:
    """Return the key of the group that shows a ticket."""
    if status in ("needs_review", "failed"):
        return "revisar"
    if state is None:
        return "cola"
    return {"ask": "cargos", "late": "cargos", "waiting": "pendientes"}.get(state.name, "guardados")


def tickets_page(error: str | None = None) -> str:
    rows = store.list_tickets(get_db())
    states = matching.read_states(get_db())
    found: dict[str, list[sqlite3.Row]] = {key: [] for key in GROUPS}
    for row in rows:
        found[ticket_group(row["status"], states.get(row["id"]))].append(row)
    return render_template(
        "tickets.html",
        groups=[(key, name, found[key]) for key, name in GROUPS.items() if found[key]],
        states=states,
        waiting=sum(state.cents for state in states.values() if state.name == "waiting"),
        label=ticket_label,
        is_on=get_ticket_reader().is_on,
        repeated=request.args.get("repeated", 0, type=int),
        error=error,
    )


def tickets() -> str:
    return tickets_page()


def upload_tickets() -> Page:
    """Store the files in the queue. If one is not a ticket, store none."""
    files = [file.read() for file in request.files.getlist("file") if file.filename]
    if not files:
        return tickets_page("Elige una foto o un PDF."), 422
    try:
        kinds = [file_kind(data) for data in files]
        for data, kind in zip(files, kinds, strict=True):
            if kind != "pdf":
                open_photo(data)
    except PhotoError as error:
        return tickets_page(str(error)), 422
    added = [
        store.add_ticket(get_db(), get_files(), data, kind)
        for data, kind in zip(files, kinds, strict=True)
    ]
    get_ticket_reader().wake()
    repeated = added.count(None)
    if len(added) == 1 and added[0] is not None:
        return redirect(url_for("ticket_detail", ticket_id=added[0]), 303)
    return redirect(url_for("tickets", repeated=repeated or None), 303)


def find_or_404(ticket_id: int) -> sqlite3.Row:
    row = store.find_ticket(get_db(), ticket_id)
    if row is None:
        abort(404)
    return row


def ticket_detail(ticket_id: int) -> str:
    row = find_or_404(ticket_id)
    return ticket_page(row, store.load_ticket(row, store.list_items(get_db(), ticket_id)))


def ticket_page(row: sqlite3.Row, ticket: Ticket, errors: list[str] | None = None) -> str:
    was_read = row["status"] in ("needs_review", "confirmed")
    points = None
    if ticket.total_cents is not None and ticket.card_cents is not None:
        points = ticket.total_cents - ticket.card_cents
    charge = matching.find_charge(get_db(), row["id"])
    state = matching.read_states(get_db()).get(row["id"])
    return render_template(
        "ticket.html",
        row=row,
        charge=charge,
        state=state,
        candidates=matching.find_candidates(get_db(), row["id"]),
        nearby=matching.list_nearby(get_db(), row["id"]) if state and not charge else [],
        ticket=ticket,
        form=request.form if errors else form_values(ticket),
        lines=typed_lines() if errors else ticket_lines(ticket),
        label=ticket_label(row),
        waiting=row["status"] == "processing"
        or (row["status"] == "queued" and get_ticket_reader().is_on),
        problems=list_problems(ticket, dates.today()) if was_read else [],
        points=points,
        errors=errors or [],
        payments=PAYMENT_NAMES,
        empty_rows=EMPTY_ROWS,
        max_length=MAX_NAME_LENGTH,
        is_on=get_ticket_reader().is_on,
        turn=row["turn"] or 0,
        has_photo=row["file_kind"] not in WITHOUT_PHOTO,
    )


def typed_amount(cents: int | None) -> str:
    """Return the text of an amount in a field."""
    if cents is None:
        return ""
    whole, rest = divmod(abs(cents), 100)
    return f"{'-' if cents < 0 else ''}{whole},{rest:02d}"


def form_values(ticket: Ticket) -> dict[str, str]:
    return {
        "merchant": ticket.merchant or "",
        "date": ticket.purchased_on.isoformat() if ticket.purchased_on else "",
        "total": typed_amount(ticket.total_cents),
        "card": typed_amount(ticket.card_cents),
        "payment": ticket.payment_method or "",
    }


def ticket_lines(ticket: Ticket) -> list[tuple[str, str, str]]:
    """Return the name, the amount and the quantity of each product."""
    return [
        (item.name, typed_amount(item.total_cents), describe_quantity(item))
        for item in ticket.items
    ]


def describe_quantity(item: Item) -> str:
    """Return for example "0,456 kg x 2,95 €". One unit says nothing new."""
    if item.quantity_milli is None or (item.quantity_milli == 1000 and item.unit != "kg"):
        return ""
    whole, rest = divmod(item.quantity_milli, 1000)
    text = f"{whole},{rest:03d}" if rest else str(whole)
    text += UNIT_NAMES.get(item.unit or "", "")
    if item.unit_price_cents is None:
        return text
    return f"{text} x {typed_amount(item.unit_price_cents)} €"


def typed_lines() -> list[tuple[str, str, str]]:
    names, amounts = request.form.getlist("item"), request.form.getlist("amount")
    return [
        (name, amount, "")
        for name, amount in zip(names, amounts, strict=False)
        if name.strip() or amount.strip()
    ]


def save_ticket(ticket_id: int) -> Page:
    """Save what the user wrote. The user can keep a ticket that does not add up."""
    row = find_or_404(ticket_id)
    if row["status"] == "processing":
        return redirect(url_for("ticket_detail", ticket_id=ticket_id), 303)
    stored = store.load_ticket(row, store.list_items(get_db(), ticket_id))
    ticket, errors = read_form(stored)
    if errors:
        return ticket_page(row, stored, errors), 422
    store.save_user_ticket(get_db(), ticket_id, ticket)
    return redirect(url_for("tickets"), 303)


def read_form(stored: Ticket) -> tuple[Ticket, list[str]]:
    """Return the ticket of the form and what is wrong in it."""
    errors = []

    def amount(text: str, name: str) -> int | None:
        if not text.strip():
            return None
        try:
            return parse_typed_amount(text)
        except AmountError as error:
            errors.append(f"{name}: «{text.strip()}» {error}.")
            return None

    merchant = " ".join(request.form.get("merchant", "").split())[:MAX_NAME_LENGTH]
    if not merchant:
        errors.append("Escribe el comercio.")
    purchased_on = None
    try:
        purchased_on = date.fromisoformat(request.form.get("date", ""))
    except ValueError:
        errors.append("Escribe la fecha.")
    if purchased_on and purchased_on > dates.today():
        errors.append("La fecha es posterior a hoy.")
    total = amount(request.form.get("total", ""), "Total")
    if total is None and not errors:
        errors.append("Escribe el total.")
    payment = request.form.get("payment", "")
    # The quantity of a product stays while its name and its amount are the same.
    known = {(item.name, typed_amount(item.total_cents)): item for item in stored.items}
    items = []
    for typed_name, cents, _quantity in typed_lines()[:MAX_ITEMS]:
        name = " ".join(typed_name.split())[:MAX_NAME_LENGTH]
        value = amount(cents, name or "Producto")
        if not name:
            errors.append(f"Escribe el producto de {cents.strip()}.")
        items.append(known.get((name, cents)) or Item(raw_name=name, name=name, total_cents=value))
    return (
        Ticket(
            merchant=merchant,
            purchased_on=purchased_on,
            purchased_at=stored.purchased_at if purchased_on == stored.purchased_on else None,
            total_cents=total,
            card_cents=amount(request.form.get("card", ""), "Pagado con tarjeta"),
            payment_method=payment if payment in PAYMENTS else None,
            items=tuple(items),
        ),
        errors,
    )


def answer_charge(ticket_id: int) -> Response:
    """Save what the user says about the bank charge. An old answer changes nothing."""
    find_or_404(ticket_id)
    answer = request.form.get("answer")
    if answer == "link":
        matching.link(get_db(), ticket_id, request.form.get("transaction", 0, type=int))
    elif answer == "refuse":
        matching.refuse(get_db(), ticket_id)
    elif answer in ("expect", "never"):
        matching.expect_charge(get_db(), ticket_id, answer == "expect")
    else:
        abort(400)
    return redirect(url_for("ticket_detail", ticket_id=ticket_id), 303)


def ticket_status(ticket_id: int) -> dict[str, object]:
    row = find_or_404(ticket_id)
    reading = row["status"] in ("queued", "processing")
    return {"reading": reading, "label": ticket_label(row), "percent": None}


def ticket_photo(ticket_id: int) -> Response:
    """Show the photo upright. The browser cannot show every format, so it is always a JPEG."""
    row = find_or_404(ticket_id)
    if row["file_kind"] in WITHOUT_PHOTO:
        abort(404)
    photo = open_photo(read_file(row))
    return Response(to_jpeg(photo, row["turn"] or 0), mimetype="image/jpeg")


def ticket_file(ticket_id: int) -> Response:
    """Download the original file. The browser never opens it as a page of the app."""
    row = find_or_404(ticket_id)
    return Response(
        read_file(row),
        mimetype="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="ticket-{ticket_id}.{row["file_kind"]}"'
        },
    )


def read_file(row: sqlite3.Row) -> bytes:
    path = original_file(get_files(), row["file_sha256"], row["file_kind"])
    if not path.exists():
        abort(404)
    return path.read_bytes()


def read_ticket(ticket_id: int) -> Response:
    """Read the ticket again, after a turn if the user asks for it."""
    row = find_or_404(ticket_id)
    if row["file_kind"] == "json":
        abort(404)
    turn = ((row["turn"] or 0) + (90 if request.form.get("turn") else 0)) % 360
    store.read_again(get_db(), ticket_id, turn)
    get_ticket_reader().wake()
    return redirect(url_for("ticket_detail", ticket_id=ticket_id), 303)


def delete_ticket(ticket_id: int) -> Response:
    if not store.delete_ticket(get_db(), get_files(), ticket_id):
        abort(404)
    return redirect(url_for("tickets"), 303)
