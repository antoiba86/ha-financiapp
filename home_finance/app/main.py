"""Flask app and routes."""

import logging
import math
import sqlite3
from datetime import date
from pathlib import Path

from flask import Flask, Response, abort, g, redirect, render_template, request, url_for
from werkzeug.wrappers import Response as BaseResponse

from . import db, import_routes
from .dates import format_date, format_month
from .import_reader import ImportReader
from .importers.extract import LayoutError, detect_layout, parse_extract
from .importers.readers import ReadError, read_table
from .ingress import INGRESS_IP, IngressPrefix
from .money import format_amount
from .transactions import PAGE_SIZE, add_up, list_months, list_page, read_filters
from .version import app_version, build_id

PORT = 8099
DATA_DIR = Path("/data")
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
MAX_FIELD_LENGTH = 60

ERROR_MESSAGES = {
    400: "La petición no es válida.",
    403: "Acceso no permitido. Abre la aplicación desde Home Assistant.",
    404: "Esta página no existe.",
    405: "Acción no permitida.",
    413: "El archivo es demasiado grande. El máximo es 16 MB.",
    500: "Ha ocurrido un error. Consulta el registro de la aplicación.",
}


def create_app(data_dir: Path, allowed_ip: str | None = INGRESS_IP) -> Flask:
    """Build the app. Only dev.py and the tests pass allowed_ip=None."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    files = data_dir / "files"
    files.mkdir(exist_ok=True)
    database = data_dir / "finance.db"
    db.migrate(database)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    # These routing redirects use absolute URLs, which are wrong behind ingress.
    app.url_map.strict_slashes = False
    app.url_map.merge_slashes = False
    app.wsgi_app = IngressPrefix(app.wsgi_app)  # type: ignore[method-assign]
    app.jinja_env.filters["money"] = format_amount
    app.jinja_env.filters["day"] = lambda value: format_date(date.fromisoformat(str(value)))
    app.jinja_env.filters["month"] = format_month
    build = build_id()

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = db.connect(database)
        connection: sqlite3.Connection = g.db
        return connection

    @app.teardown_appcontext
    def close_db(_error: BaseException | None) -> None:
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.before_request
    def check_request() -> None:
        if allowed_ip is not None and request.remote_addr != allowed_ip:
            abort(403)
        # Forms are only accepted from the app's own pages.
        if request.method == "POST" and request.headers.get(
            "Sec-Fetch-Site", "same-origin"
        ) not in ("same-origin", "none"):
            abort(403)

    @app.after_request
    def add_headers(response: Response) -> Response:
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; form-action 'self'; "
            "frame-ancestors 'self'; object-src 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.context_processor
    def template_globals() -> dict[str, str]:
        return {"version": app_version(), "build": build}

    def error_page(error: Exception) -> tuple[str, int]:
        code = getattr(error, "code", None) or 500
        message = ERROR_MESSAGES.get(code, ERROR_MESSAGES[500])
        return render_template("error.html", code=code, message=message), code

    for code in ERROR_MESSAGES:
        app.register_error_handler(code, error_page)

    def account_list() -> list[sqlite3.Row]:
        return get_db().execute("SELECT id, name, bank FROM accounts ORDER BY name").fetchall()

    @app.get("/")
    def home() -> str:
        return render_template("home.html", accounts=account_list())

    @app.get("/transactions")
    def transactions() -> str:
        connection = get_db()
        accounts = account_list()
        months = list_months(connection)
        filters = read_filters(
            request.args.get("account"),
            request.args.get("month"),
            {account["id"] for account in accounts},
            months,
        )
        totals = add_up(connection, filters)
        pages = max(1, math.ceil(totals.count / PAGE_SIZE))
        page = min(max(1, request.args.get("page", 1, type=int)), pages)
        return render_template(
            "transactions.html",
            accounts=accounts,
            months=months,
            filters=filters,
            totals=totals,
            rows=list_page(connection, filters, page),
            page=page,
            pages=pages,
            several=filters.account_id is None and len(accounts) > 1,
        )

    reader = ImportReader(database)
    app.extensions["import_reader"] = reader
    import_routes.register(app, get_db, files, reader)
    # A restart can leave files that nobody has read.
    reader.wake()

    @app.get("/more")
    def more() -> str:
        return render_template("more.html")

    def accounts_page(error: str | None = None, form: dict[str, str] | None = None) -> str:
        return render_template(
            "accounts.html", accounts=account_list(), form=form or {}, error=error
        )

    @app.get("/accounts")
    def accounts() -> str:
        return accounts_page()

    @app.post("/accounts")
    def create_account() -> BaseResponse | tuple[str, int]:
        form = {key: request.form.get(key, "").strip() for key in ("name", "bank")}
        error = None
        if not form["name"] or not form["bank"]:
            error = "Escribe el nombre de la cuenta y el banco."
        elif max(map(len, form.values())) > MAX_FIELD_LENGTH:
            error = f"Usa como máximo {MAX_FIELD_LENGTH} caracteres."
        else:
            try:
                get_db().execute(
                    "INSERT INTO accounts (name, bank) VALUES (?, ?)", (form["name"], form["bank"])
                )
            except sqlite3.IntegrityError:
                error = "Ya tienes una cuenta con ese nombre."
        if error:
            return accounts_page(error, form), 422
        return redirect(url_for("accounts"), 303)

    @app.post("/accounts/<int:account_id>/delete")
    def delete_account(account_id: int) -> BaseResponse | tuple[str, int]:
        try:
            deleted = get_db().execute("DELETE FROM accounts WHERE id = ?", (account_id,)).rowcount
        except sqlite3.IntegrityError:
            return accounts_page(
                "Esta cuenta tiene movimientos. Para eliminarla, deshaz antes sus importaciones."
            ), 409
        if not deleted:
            abort(404)
        return redirect(url_for("accounts"), 303)

    @app.get("/diagnostics")
    def diagnostics() -> str:
        return render_template("diagnostics.html", database=database_info(), upload=None)

    @app.post("/diagnostics/upload")
    def test_upload() -> str:
        """Say what the app can read in an upload. Nothing is stored."""
        file = request.files.get("file")
        upload = None
        if file and file.filename:
            data = file.read()
            upload = {"name": file.filename, "bytes": len(data), **describe_extract(data)}
        return render_template(
            "diagnostics.html", database=database_info(), upload=upload, missing=upload is None
        )

    @app.get("/diagnostics/download")
    def test_download() -> Response:
        return Response(
            "\ufefffecha;concepto;importe\r\n01/01/2026;Prueba de descarga;-1,23\r\n",
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="prueba.csv"'},
        )

    def database_info() -> dict[str, int | str]:
        return {
            "version": db.schema_version(get_db()),
            "mode": get_db().execute("PRAGMA journal_mode").fetchone()[0].upper(),
        }

    return app


def describe_extract(data: bytes) -> dict[str, object]:
    """Summarise an extract without showing any amount or description."""
    try:
        table = read_table(data)
        extract = parse_extract(table, detect_layout(table))
    except (ReadError, LayoutError) as error:
        return {"problem": str(error)}
    summary: dict[str, object] = {
        "kind": table.kind,
        "rows": len(extract.rows),
        "errors": extract.errors,
    }
    if extract.rows:
        dates = [row.booked_on for row in extract.rows]
        summary |= {"first": format_date(min(dates)), "last": format_date(max(dates))}
    return summary


def main() -> None:
    from waitress import serve

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app(DATA_DIR)
    logging.info("Version %s, build %s, listening on port %s", app_version(), build_id(), PORT)
    serve(
        app,
        host="0.0.0.0",  # noqa: S104 (only ingress is accepted, see check_request)
        port=PORT,
        threads=4,
        ident=None,
        max_request_body_size=MAX_UPLOAD_BYTES + 1024 * 1024,
    )


if __name__ == "__main__":
    main()
