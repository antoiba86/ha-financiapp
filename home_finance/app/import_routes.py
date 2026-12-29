"""Pages to import an extract: upload, columns, preview, confirm and undo."""

import sqlite3
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from flask import Flask, abort, redirect, render_template, request, url_for
from openpyxl.utils import get_column_letter
from werkzeug.wrappers import Response

from . import imports
from .dates import DATE_FORMATS, format_date
from .db import transaction
from .importers.columns import HEADER_SEARCH_ROWS, guess_columns, is_complete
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
from .importers.readers import ReadError, Table, read_table
from .money import MARKS

MAX_FILENAME_LENGTH = 120
SHOWN_ROWS = 200
SHOWN_DUPLICATES = 2000
SAMPLE_ROWS = 20
MIN_HEADER_CELLS = 3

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


def register(app: Flask, get_db: Callable[[], sqlite3.Connection], files: Path) -> None:
    def import_page(error: str | None = None, account_id: int | None = None) -> str:
        accounts = get_db().execute("SELECT id, name, bank FROM accounts ORDER BY name").fetchall()
        return render_template(
            "import.html",
            accounts=accounts,
            batches=imports.list_batches(get_db()),
            error=error,
            account_id=account_id,
        )

    def find_draft(draft_id: int) -> sqlite3.Row | None:
        """Return None when the draft was confirmed or cancelled, for example on another tab."""
        draft: sqlite3.Row | None = (
            get_db()
            .execute(
                "SELECT draft.id, account_id, filename, data, layout, "
                "accounts.name AS account, accounts.currency FROM import_drafts AS draft "
                "JOIN accounts ON accounts.id = account_id WHERE draft.id = ?",
                (draft_id,),
            )
            .fetchone()
        )
        return draft

    def preview_page(
        draft: sqlite3.Row, table: Table, layout: Layout, error: str | None = None
    ) -> str:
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
        choices = _header_choices(table)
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

    @app.get("/import")
    def import_file() -> str:
        return import_page(account_id=request.args.get("account", type=int))

    @app.post("/import")
    def upload_extract() -> Page:
        account_id = request.form.get("account", type=int)
        account = get_db().execute("SELECT id FROM accounts WHERE id = ?", (account_id,)).fetchone()
        if account_id is None or account is None:
            return import_page("Elige la cuenta del extracto."), 422
        file = request.files.get("file")
        if file is None or not file.filename:
            return import_page("Elige un archivo.", account_id), 422
        data = file.read()
        layout = None
        try:
            table = read_table(data)
            layout = imports.find_profile(get_db(), account_id, table) or detect_layout(table)
        except ReadError as error:
            return import_page(str(error), account_id), 422
        except LayoutError as error:
            if not _header_choices(table):
                return import_page(str(error), account_id), 422
        filename = file.filename[-MAX_FILENAME_LENGTH:]
        draft_id = imports.create_draft(get_db(), account_id, filename, data, layout)
        page = "import_preview" if layout else "import_columns"
        return redirect(url_for(page, draft_id=draft_id), 303)

    @app.get("/import/<int:draft_id>")
    def import_preview(draft_id: int) -> Page:
        draft = find_draft(draft_id)
        if draft is None:
            return redirect(url_for("import_file"), 303)
        if not draft["layout"]:
            return redirect(url_for("import_columns", draft_id=draft_id), 303)
        return preview_page(draft, read_table(draft["data"]), imports.load_layout(draft["layout"]))

    @app.get("/import/<int:draft_id>/columns")
    def import_columns(draft_id: int) -> Page:
        draft = find_draft(draft_id)
        if draft is None:
            return redirect(url_for("import_file"), 303)
        table = read_table(draft["data"])
        error = None
        if not draft["layout"] and "header" not in request.args:
            try:
                detect_layout(table)
            except AmbiguousAmountsError as problem:
                error = str(problem)
            except LayoutError:
                error = "No reconocemos este archivo. Indica qué hay en cada columna."
        return columns_page(draft, table, error)

    @app.post("/import/<int:draft_id>/columns")
    def save_columns(draft_id: int) -> Page:
        draft = find_draft(draft_id)
        if draft is None:
            return redirect(url_for("import_file"), 303)
        table = read_table(draft["data"])
        try:
            layout = _read_layout_form(table)
        except LayoutError as error:
            return columns_page(draft, table, str(error)), 422
        get_db().execute(
            "UPDATE import_drafts SET layout = ? WHERE id = ?",
            (imports.dump_layout(layout), draft_id),
        )
        return redirect(url_for("import_preview", draft_id=draft_id), 303)

    @app.post("/import/<int:draft_id>/confirm")
    def confirm_import(draft_id: int) -> Page:
        with transaction(get_db()):
            draft = find_draft(draft_id)
            if draft is None or not draft["layout"]:
                return redirect(url_for("import_file"), 303)
            table = read_table(draft["data"])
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
            batch_id = imports.save_import(get_db(), files, draft, table, layout, plan, include)
        return redirect(url_for("import_detail", batch_id=batch_id), 303)

    @app.post("/import/<int:draft_id>/cancel")
    def cancel_import(draft_id: int) -> Response:
        get_db().execute("DELETE FROM import_drafts WHERE id = ?", (draft_id,))
        return redirect(url_for("import_file"), 303)

    @app.get("/imports/<int:batch_id>")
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

    @app.post("/imports/<int:batch_id>/undo")
    def undo_import(batch_id: int) -> Response:
        if not imports.undo_import(get_db(), files, batch_id):
            abort(404)
        return redirect(url_for("import_file"), 303)


def _date_range(extract: Extract) -> tuple[date, date] | None:
    dates = [row.booked_on for row in extract.rows]
    return (min(dates), max(dates)) if dates else None


def _text(cell: object) -> str:
    if isinstance(cell, date | datetime):
        return format_date(cell)
    text = "" if cell is None else str(cell).strip()
    return text if len(text) <= 30 else text[:29] + "…"


def _header_choices(table: Table) -> dict[int, str]:
    """Return the rows that can be the header, with their first cells."""
    choices = {}
    for index, row in enumerate(table.rows[:HEADER_SEARCH_ROWS]):
        cells = [text for cell in row if (text := _text(cell))]
        if len(cells) >= MIN_HEADER_CELLS:
            choices[index] = f"Fila {index + 1}: {', '.join(cells[:4])}"
    return choices


def _best_header(table: Table, choices: dict[int, str]) -> int:
    """Prefer the row with the most known names. On a draw, take the first one."""
    return max(choices, key=lambda index: len(guess_columns(table.rows[index])))


def _column_options(table: Table, header_row: int) -> list[tuple[str, str]]:
    """Name each column by its letter, its header and an example."""
    header = table.rows[header_row]
    body = table.rows[header_row + 1 : header_row + 1 + SAMPLE_ROWS]
    options = []
    for index in range(max(map(len, [header, *body]))):
        name = _text(header[index]) if index < len(header) else ""
        examples = (_text(row[index]) for row in body if index < len(row))
        example = next(filter(None, examples), "")
        if name or example:
            label = " · ".join(filter(None, [get_column_letter(index + 1), name, example]))
            options.append((str(index), label))
    return options


def _read_layout_form(table: Table) -> Layout:
    header_row = request.form.get("header", type=int)
    if header_row is None or header_row not in _header_choices(table):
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
