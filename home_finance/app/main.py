"""Flask app and routes."""

import logging
import sqlite3
from pathlib import Path

from flask import Flask, Response, abort, g, redirect, render_template, request, url_for

from . import db
from .ingress import INGRESS_IP, IngressPrefix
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
    (data_dir / "files").mkdir(exist_ok=True)
    database = data_dir / "finance.db"
    db.migrate(database)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    # These routing redirects use absolute URLs, which are wrong behind ingress.
    app.url_map.strict_slashes = False
    app.url_map.merge_slashes = False
    app.wsgi_app = IngressPrefix(app.wsgi_app)
    build = build_id()

    def get_db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = db.connect(database)
        return g.db

    @app.teardown_appcontext
    def close_db(_error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.before_request
    def check_request():
        if allowed_ip is not None and request.remote_addr != allowed_ip:
            abort(403)
        # Forms are only accepted from the app's own pages.
        if request.method == "POST" and request.headers.get(
            "Sec-Fetch-Site", "same-origin"
        ) not in ("same-origin", "none"):
            abort(403)

    @app.after_request
    def add_headers(response):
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
    def template_globals():
        return {"version": app_version(), "build": build}

    def error_page(error):
        code = getattr(error, "code", None) or 500
        message = ERROR_MESSAGES.get(code, ERROR_MESSAGES[500])
        return render_template("error.html", code=code, message=message), code

    for code in ERROR_MESSAGES:
        app.register_error_handler(code, error_page)

    def account_list() -> list[sqlite3.Row]:
        return get_db().execute("SELECT id, name, bank FROM accounts ORDER BY name").fetchall()

    @app.get("/")
    def home():
        return render_template("home.html", accounts=account_list())

    @app.get("/transactions")
    def transactions():
        return render_template("not_ready.html", title="Movimientos", section="transactions")

    @app.get("/import")
    def import_file():
        return render_template("not_ready.html", title="Importar", section="import")

    @app.get("/more")
    def more():
        return render_template("more.html")

    @app.get("/accounts")
    def accounts():
        return render_template("accounts.html", accounts=account_list(), form={}, error=None)

    @app.post("/accounts")
    def create_account():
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
            page = render_template(
                "accounts.html", accounts=account_list(), form=form, error=error
            )
            return page, 422
        return redirect(url_for("accounts"), 303)

    @app.post("/accounts/<int:account_id>/delete")
    def delete_account(account_id: int):
        deleted = get_db().execute("DELETE FROM accounts WHERE id = ?", (account_id,)).rowcount
        if not deleted:
            abort(404)
        return redirect(url_for("accounts"), 303)

    @app.get("/diagnostics")
    def diagnostics():
        return render_template("diagnostics.html", database=database_info(), upload=None)

    @app.post("/diagnostics/upload")
    def test_upload():
        """Read an upload to prove it arrives. Nothing is stored."""
        file = request.files.get("file")
        upload = None
        if file and file.filename:
            upload = {"name": file.filename, "bytes": len(file.read())}
        return render_template(
            "diagnostics.html", database=database_info(), upload=upload, missing=upload is None
        )

    @app.get("/diagnostics/download")
    def test_download():
        return Response(
            "\ufefffecha;concepto;importe\r\n01/01/2026;Prueba de descarga;-1,23\r\n",
            mimetype="text/csv",
            headers={"Content-Disposition": 'attachment; filename="prueba.csv"'},
        )

    def database_info() -> dict:
        return {
            "version": db.schema_version(get_db()),
            "mode": get_db().execute("PRAGMA journal_mode").fetchone()[0].upper(),
        }

    return app


def main() -> None:
    from waitress import serve

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = create_app(DATA_DIR)
    logging.info("Version %s, build %s, listening on port %s", app_version(), build_id(), PORT)
    serve(
        app,
        host="0.0.0.0",
        port=PORT,
        threads=4,
        ident=None,
        max_request_body_size=MAX_UPLOAD_BYTES + 1024 * 1024,
    )


if __name__ == "__main__":
    main()
