"""Flask app and routes."""

import logging
from datetime import date
from pathlib import Path

from flask import Flask, Response, abort, g, render_template, request

from . import (
    account_routes,
    budget_routes,
    category_routes,
    db,
    import_routes,
    intake_routes,
    recurring_routes,
    ticket_routes,
)
from .categorise import classify_new
from .context import get_db
from .dates import format_date, format_month
from .import_reader import ImportReader
from .importers.extract import LayoutError, detect_layout, parse_extract
from .importers.readers import ReadError, read_table
from .ingress import INGRESS_IP, IngressPrefix, is_internal
from .matching import link_clear
from .money import format_amount
from .options import Options, read_options
from .publisher import SensorPublisher
from .tickets.queue import Reader, TicketReader
from .version import app_version, build_id

PORT = 8099
DATA_DIR = Path("/data")
MAX_UPLOAD_BYTES = 16 * 1024 * 1024

ERROR_MESSAGES = {
    400: "La petición no es válida.",
    403: "Acceso no permitido. Abre la aplicación desde Home Assistant.",
    404: "Esta página no existe.",
    405: "Acción no permitida.",
    413: "El archivo es demasiado grande. El máximo es 16 MB.",
    500: "Ha ocurrido un error. Consulta el registro de la aplicación.",
}


def create_app(
    data_dir: Path,
    allowed_ip: str | None = INGRESS_IP,
    intake_token: str | None = None,
    model: Reader | None = None,
    sensors: bool = False,
) -> Flask:
    """Build the app. Only dev.py and the tests pass allowed_ip=None."""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    files = data_dir / "files"
    files.mkdir(exist_ok=True)
    database = data_dir / "finance.db"
    db.migrate(database)
    classify_stored(database)

    app = Flask(__name__)
    app.config["DATABASE"] = database
    app.config["FILES"] = files
    app.config["INTAKE_TOKEN"] = intake_token
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    # These routing redirects use absolute URLs, which are wrong behind ingress.
    app.url_map.strict_slashes = False
    app.url_map.merge_slashes = False
    app.wsgi_app = IngressPrefix(app.wsgi_app)  # type: ignore[method-assign]
    app.jinja_env.filters["money"] = format_amount
    app.jinja_env.filters["day"] = lambda value: format_date(date.fromisoformat(str(value)))
    app.jinja_env.filters["month"] = format_month
    build = build_id()

    @app.teardown_appcontext
    def close_db(_error: BaseException | None) -> None:
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.before_request
    def check_request() -> None:
        # The intake is only for Home Assistant itself. It asks for a token.
        intake = request.endpoint in intake_routes.ENDPOINTS and is_internal(request.remote_addr)
        if allowed_ip is not None and request.remote_addr != allowed_ip and not intake:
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

    # The mutation test runs every test that calls a function, and it does not test a function with
    # a decorator. So the pages are plain functions, and "register" only gives their addresses.
    account_routes.register(app)
    budget_routes.register(app)
    category_routes.register(app)
    recurring_routes.register(app)
    reader = ImportReader(database, files)
    app.extensions["import_reader"] = reader
    import_routes.register(app)
    intake_routes.register(app)
    # A restart can leave files that nobody has read.
    reader.wake()
    ticket_reader = TicketReader(database, files, model)
    app.extensions["ticket_reader"] = ticket_reader
    ticket_routes.register(app)
    ticket_reader.start()
    publisher = SensorPublisher(database, sensors)
    publisher.start()

    @app.get("/more")
    def more() -> str:
        return render_template("more.html")

    @app.get("/diagnostics")
    def diagnostics() -> str:
        return render_template(
            "diagnostics.html", database=database_info(), sensors=publisher.status, upload=None
        )

    @app.post("/diagnostics/upload")
    def test_upload() -> str:
        """Say what the app can read in an upload. Nothing is stored."""
        file = request.files.get("file")
        upload = None
        if file and file.filename:
            data = file.read()
            upload = {"name": file.filename, "bytes": len(data), **describe_extract(data)}
        return render_template(
            "diagnostics.html",
            database=database_info(),
            sensors=publisher.status,
            upload=upload,
            missing=upload is None,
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


def classify_stored(database: Path) -> None:
    """Classify and link what an older version stored."""
    connection = db.connect(database)
    try:
        with db.transaction(connection):
            classify_new(connection)
            link_clear(connection)
    finally:
        connection.close()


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
    options: Options = read_options(DATA_DIR / "options.json")
    app = create_app(
        DATA_DIR,
        intake_token=options.intake_token,
        model=options.model,
        sensors=options.sensors,
    )
    logging.info("Version %s, build %s, listening on port %s", app_version(), build_id(), PORT)
    serve(
        app,
        host="0.0.0.0",  # noqa: S104 (see check_request for who can enter)
        port=PORT,
        threads=4,
        ident=None,
        max_request_body_size=MAX_UPLOAD_BYTES + 1024 * 1024,
    )


if __name__ == "__main__":
    main()
