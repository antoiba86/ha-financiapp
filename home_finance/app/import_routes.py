"""Pages to import an extract: upload, columns, preview, confirm and undo."""

import sqlite3
from datetime import date

from flask import Flask, abort, redirect, render_template, request, url_for
from openpyxl.utils import get_column_letter
from werkzeug.wrappers import Response

from . import imports
from .context import get_db, get_files, get_reader
from .dates import DATE_FORMATS
from .db import transaction
from .importers.columns import guess_columns, header_choices, is_complete, short_text
from .importers.extract import (
    AmbiguousAmountsError,
    Extract,
    Layout,
    LayoutError,
    amount_marks,
    detect_layout,
    guess_date_format,
    layout_signature,
    parse_extract,
)
from .importers.readers import Table
from .money import MARKS

MAX_FILENAME_LENGTH = 120
SHOWN_ROWS = 200
SHOWN_DUPLICATES = 2000
SAMPLE_ROWS = 20

MAIN_ROLES = {
    "booked_on": "Fecha",
    "description": "Concepto",
    "amount": "Importe",
    "debit": "Cargo",
    "credit": "Abono",
    "balance": "Saldo",
}
OTHER_ROLES = {
    "value_on": "Fecha valor",
    "details": "Más detalle del concepto",
    "notes": "Observaciones",
    "currency": "Divisa",
    "bank_id": "Identificador del banco",
    "bank_type": "Tipo de movimiento",
    "name": "Comercio",
    "mcc": "Código del comercio (MCC)",
    "fee": "Comisión",
    "tax": "Impuestos",
}
DATE_LABELS = {
    "%d/%m/%Y": "31/12/2031",
    "%Y-%m-%d": "2031-12-31",
    "%d-%m-%Y": "31-12-2031",
    "%d.%m.%Y": "31.12.2031",
    "%Y/%m/%d": "2031/12/31",
    "%d/%m/%y": "31/12/31",
}
MARK_LABELS = {",": "Coma: 1.234,56", ".": "Punto: 1,234.56"}

Page = str | tuple[str, int] | Response


def register(app: Flask) -> None:
    app.get("/import")(import_file)
    app.post("/import")(upload_extract)
    app.get("/import/<int:draft_id>")(import_preview)
    app.get("/import/<int:draft_id>/status")(import_status)
    app.post("/import/<int:draft_id>/account")(save_account)
    app.get("/import/<int:draft_id>/columns")(import_columns)
    app.post("/import/<int:draft_id>/columns")(save_columns)
    app.post("/import/<int:draft_id>/confirm")(confirm_import)
    app.post("/import/<int:draft_id>/cancel")(cancel_import)
    app.get("/imports/<int:batch_id>")(import_detail)
    app.post("/imports/<int:batch_id>/undo")(undo_import)


def list_accounts() -> list[sqlite3.Row]:
    return get_db().execute("SELECT id, name, bank FROM accounts ORDER BY name").fetchall()


def import_page(error: str | None = None, account_id: int | None = None) -> str:
    return render_template(
        "import.html",
        accounts=list_accounts(),
        drafts=imports.list_drafts(get_db()),
        draft_label=lambda draft: imports.draft_label(draft, get_reader().progress(draft["id"])),
        batches=imports.list_batches(get_db()),
        error=error,
        account_id=account_id,
    )


def find_draft(draft_id: int) -> sqlite3.Row | None:
    """Return None when the draft was confirmed or cancelled, for example on another tab."""
    draft: sqlite3.Row | None = (
        get_db()
        .execute(
            "SELECT draft.id, account_id, filename, status, attempts, error, content, layout, "
            "accounts.name AS account, accounts.currency FROM import_drafts AS draft "
            "LEFT JOIN accounts ON accounts.id = account_id WHERE draft.id = ?",
            (draft_id,),
        )
        .fetchone()
    )
    return draft


def open_draft(draft_id: int) -> sqlite3.Row | Response:
    """Return a draft that was read, or the way to the page that says what happens."""
    draft = find_draft(draft_id)
    if draft is None:
        return redirect(url_for("import_file"), 303)
    if draft["status"] != "ready" or draft["account_id"] is None:
        return redirect(url_for("import_preview", draft_id=draft_id), 303)
    return draft


def preview_page(draft: sqlite3.Row, table: Table, layout: Layout, error: str | None = None) -> str:
    extract = parse_extract(table, layout, draft["currency"])
    plan = imports.make_plan(get_db(), draft["account_id"], extract)
    return render_template(
        "import_preview.html",
        draft=draft,
        plan=plan,
        shown=SHOWN_ROWS,
        shown_duplicates=SHOWN_DUPLICATES,
        error=error,
        dates=_date_range(extract),
        fees=sum(row.fee_cents for row in extract.rows),
        other_account=imports.other_account_with_format(
            get_db(), draft["account_id"], layout_signature(table, layout)
        ),
    )


def columns_page(draft: sqlite3.Row, table: Table, error: str | None = None) -> str:
    choices = header_choices(table.rows)
    saved = imports.load_layout(draft["layout"]) if draft["layout"] else None
    header_row = request.values.get("header", type=int)
    if header_row not in choices:
        header_row = saved.header_row if saved else _best_header(table, choices)
    if saved and saved.header_row == header_row:
        columns, date_format = saved.columns, saved.date_format
        mark: str | None = saved.decimal_mark
    else:
        columns = guess_columns(table.rows[header_row])
        marks = amount_marks(table, header_row, columns)
        date_format = guess_date_format(table, header_row, columns)
        mark = marks[0] if len(marks) == 1 else None
    chosen = {role: str(index) for role, index in columns.items()}
    if request.method == "POST":
        chosen = {role: request.form.get(role, "") for role in MAIN_ROLES | OTHER_ROLES}
        date_format = request.form.get("date_format", date_format)
        mark = request.form.get("decimal_mark")
    return render_template(
        "import_columns.html",
        draft=draft,
        error=error,
        headers=choices,
        header_row=header_row,
        options=_column_options(table, header_row),
        chosen=chosen,
        main_roles=MAIN_ROLES,
        other_roles=OTHER_ROLES,
        date_format=date_format,
        date_labels=DATE_LABELS,
        mark=mark,
        mark_labels=MARK_LABELS,
    )


def import_file() -> str:
    return import_page(account_id=request.args.get("account", type=int))


def upload_extract() -> Page:
    account_id = request.form.get("account", type=int)
    account = get_db().execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
    if account_id is None or account is None:
        return import_page("Elige la cuenta del extracto."), 422
    file = request.files.get("file")
    if file is None or not file.filename:
        return import_page("Elige un archivo.", account_id), 422
    filename = file.filename[-MAX_FILENAME_LENGTH:]
    draft_id = imports.create_draft(get_db(), account_id, filename, file.read())
    get_reader().wake()
    return redirect(url_for("import_preview", draft_id=draft_id), 303)


def import_preview(draft_id: int) -> Page:
    draft = find_draft(draft_id)
    if draft is None:
        return redirect(url_for("import_file"), 303)
    if draft["status"] != "ready":
        progress = get_reader().progress(draft_id)
        return render_template(
            "import_reading.html",
            draft=draft,
            label=imports.draft_label(draft, progress),
            percent=progress and imports.percent(progress),
        )
    if draft["account_id"] is None:
        return choose_account_page(draft)
    if not draft["layout"]:
        return redirect(url_for("import_columns", draft_id=draft_id), 303)
    table = Table.load(draft["content"])
    return preview_page(draft, table, imports.load_layout(draft["layout"]))


def choose_account_page(draft: sqlite3.Row, error: str | None = None) -> str:
    return render_template(
        "import_account.html", draft=draft, accounts=list_accounts(), error=error
    )


def save_account(draft_id: int) -> Page:
    """Give an account to a file from an automation."""
    draft = find_draft(draft_id)
    if draft is None:
        return redirect(url_for("import_file"), 303)
    if draft["status"] == "ready" and draft["account_id"] is None:
        account_id = request.form.get("account", type=int)
        if account_id is None or account_id not in {row["id"] for row in list_accounts()}:
            return choose_account_page(draft, "Elige la cuenta del extracto."), 422
        saved = imports.find_profile(get_db(), account_id, Table.load(draft["content"]))
        layout = imports.dump_layout(saved) if saved else draft["layout"]
        get_db().execute(
            "UPDATE import_drafts SET account_id = ?, layout = ? WHERE id = ?",
            (account_id, layout, draft_id),
        )
    return redirect(url_for("import_preview", draft_id=draft_id), 303)


def import_status(draft_id: int) -> dict[str, bool | str | int | None]:
    draft = (
        get_db()
        .execute(
            "SELECT status, attempts, layout, accounts.name AS account FROM import_drafts "
            "LEFT JOIN accounts ON accounts.id = account_id WHERE import_drafts.id = ?",
            (draft_id,),
        )
        .fetchone()
    )
    if draft is None:
        return {"reading": False, "label": "Ya no está pendiente", "percent": None}
    progress = get_reader().progress(draft_id)
    return {
        "reading": draft["status"] == "reading",
        "label": imports.draft_label(draft, progress),
        "percent": progress and imports.percent(progress),
    }


def import_columns(draft_id: int) -> Page:
    draft = open_draft(draft_id)
    if isinstance(draft, Response):
        return draft
    table = Table.load(draft["content"])
    error = None
    if not draft["layout"] and "header" not in request.args:
        try:
            detect_layout(table)
        except AmbiguousAmountsError as problem:
            error = str(problem)
        except LayoutError:
            error = "No reconocemos este archivo. Indica qué hay en cada columna."
    return columns_page(draft, table, error)


def save_columns(draft_id: int) -> Page:
    draft = open_draft(draft_id)
    if isinstance(draft, Response):
        return draft
    table = Table.load(draft["content"])
    try:
        layout = _read_layout_form(table)
    except LayoutError as error:
        return columns_page(draft, table, str(error)), 422
    get_db().execute(
        "UPDATE import_drafts SET layout = ? WHERE id = ?",
        (imports.dump_layout(layout), draft_id),
    )
    return redirect(url_for("import_preview", draft_id=draft_id), 303)


def confirm_import(draft_id: int) -> Page:
    with transaction(get_db()):
        draft = open_draft(draft_id)
        if isinstance(draft, Response):
            return draft
        if not draft["layout"]:
            return redirect(url_for("import_columns", draft_id=draft_id), 303)
        table = Table.load(draft["content"])
        layout = imports.load_layout(draft["layout"])
        extract = parse_extract(table, layout, draft["currency"])
        plan = imports.make_plan(get_db(), draft["account_id"], extract)
        if request.form.get("plan") != plan.fingerprint:
            message = "Algo ha cambiado desde que abriste esta página. Revísala otra vez."
            return preview_page(draft, table, layout, message), 409
        include = set(request.form.getlist("include", type=int)) & plan.matches.keys()
        if not plan.new and not include:
            message = "No hay nada que importar."
            return preview_page(draft, table, layout, message), 422
        batch_id = imports.save_import(get_db(), get_files(), draft, table, layout, plan, include)
    return redirect(url_for("import_detail", batch_id=batch_id), 303)


def cancel_import(draft_id: int) -> Response:
    get_db().execute("DELETE FROM import_drafts WHERE id = ?", (draft_id,))
    get_reader().cancel(draft_id)
    return redirect(url_for("import_file"), 303)


def import_detail(batch_id: int) -> str:
    batches = imports.list_batches(get_db(), batch_id)
    if not batches:
        abort(404)
    rows = (
        get_db()
        .execute(
            "SELECT booked_on, amount_cents, raw_description, bank_name FROM transactions "
            "WHERE batch_id = ? ORDER BY booked_on DESC, id LIMIT ?",
            (batch_id, SHOWN_ROWS),
        )
        .fetchall()
    )
    return render_template(
        "import_detail.html",
        batch=batches[0],
        rows=rows,
        dependents=imports.dependent_batches(get_db(), batch_id),
    )


def undo_import(batch_id: int) -> Response:
    if not imports.undo_import(get_db(), get_files(), batch_id):
        abort(404)
    return redirect(url_for("import_file"), 303)


def _date_range(extract: Extract) -> tuple[date, date] | None:
    dates = [row.booked_on for row in extract.rows]
    return (min(dates), max(dates)) if dates else None


def _best_header(table: Table, choices: dict[int, str]) -> int:
    """Prefer the row with the most known names. On a draw, take the first one."""
    return max(choices, key=lambda index: len(guess_columns(table.rows[index])))


def _column_options(table: Table, header_row: int) -> list[tuple[str, str]]:
    """Name each column by its letter, its header and an example."""
    header = table.rows[header_row]
    body = table.rows[header_row + 1 : header_row + 1 + SAMPLE_ROWS]
    options = []
    for index in range(max(map(len, [header, *body]))):
        name = short_text(header[index]) if index < len(header) else ""
        examples = (short_text(row[index]) for row in body if index < len(row))
        example = next(filter(None, examples), "")
        if name or example:
            label = " · ".join(filter(None, [get_column_letter(index + 1), name, example]))
            options.append((str(index), label))
    return options


def _read_layout_form(table: Table) -> Layout:
    header_row = request.form.get("header", type=int)
    if header_row is None or header_row not in header_choices(table.rows):
        raise LayoutError("Elige la fila con los nombres de las columnas.")
    allowed = {value for value, _label in _column_options(table, header_row)}
    columns = {
        role: int(value)
        for role in MAIN_ROLES | OTHER_ROLES
        if (value := request.form.get(role, "")) in allowed
    }
    if "amount" in columns:
        columns.pop("debit", None)
        columns.pop("credit", None)
    if not is_complete(columns):
        raise LayoutError("Elige la fecha, el concepto y el importe (o el cargo y el abono).")
    if len(set(columns.values())) < len(columns):
        raise LayoutError("Has elegido la misma columna para dos datos.")
    date_format = request.form.get("date_format", "")
    if date_format not in DATE_FORMATS:
        raise LayoutError("Elige el formato de la fecha.")
    mark = next((item for item in MARKS if item == request.form.get("decimal_mark")), None)
    if mark is None:
        raise LayoutError("Elige si los decimales van con coma o con punto.")
    return Layout(header_row, columns, date_format, mark)
