import datetime
import io
import threading

import pytest
from test_import import UNKNOWN, account, count, database, summary, text, upload

from app import db, import_reader, imports
from app.import_reader import ImportReader
from app.importers.readers import Table, read_table
from app.main import create_app
from extracts import BBVA_ROWS, bbva_xlsx, generic_xls, trade_republic_csv

__all__ = ["account", "database"]  # fixtures


@pytest.fixture
def paused(monkeypatch):
    """Stop the reader in the middle of a file, at row 1350 of 3000."""
    reached, resume = threading.Event(), threading.Event()

    def read(data, progress):
        progress(1350, 3000)
        reached.set()
        assert resume.wait(2)
        return read_table(data)

    monkeypatch.setattr(import_reader, "read_table", read)
    yield reached, resume
    resume.set()


def send(client, data):
    form = {"account": 1, "file": (io.BytesIO(data), "enero.xlsx")}
    return client.post("/import", data=form)


def test_the_upload_does_not_wait_for_the_reading(client, account, database, paused):
    reached, resume = paused
    assert send(client, bbva_xlsx()).headers["Location"].endswith("/import/1")
    assert reached.wait(2)
    label = "Leyendo el archivo… 45 % · fila 1.350 de 3.000"
    status = client.get("/import/1/status").json
    assert status == {"reading": True, "label": label, "percent": 45}
    page = text(client.get("/import/1"))
    assert label in page and 'max="100" value="45"' in page and "data-reload" in page
    assert label in text(client.get("/import"))
    # Nothing can be done with the file yet.
    for response in (
        client.get("/import/1/columns"),
        client.post("/import/1/columns"),
        client.post("/import/1/confirm"),
    ):
        assert response.headers["Location"].endswith("/import/1")

    resume.set()
    client.application.extensions["import_reader"].wait()
    status = client.get("/import/1/status").json
    assert (status["reading"], status["label"]) == (False, "Listo para revisar")
    assert "Listo para revisar" in text(client.get("/import"))
    assert summary(client, "/import/1")["Nuevos"] == 3


def test_a_file_that_waits_has_no_percentage(client, account, paused):
    reached, _resume = paused
    send(client, bbva_xlsx())
    assert reached.wait(2)
    send(client, bbva_xlsx())
    label = "Esperando para leer el archivo…"
    expected = {"reading": True, "label": label, "percent": None}
    assert client.get("/import/2/status").json == expected
    assert 'max="100">' in text(client.get("/import/2"))


def test_a_draft_cancelled_while_it_is_read_stays_away(client, account, database, paused):
    reached, resume = paused
    send(client, bbva_xlsx())
    assert reached.wait(2)
    client.post("/import/1/cancel")
    resume.set()
    client.application.extensions["import_reader"].wait()
    assert count(database, "import_drafts") == 0
    status = client.get("/import/1/status").json
    assert (status["reading"], status["label"]) == (False, "Ya no está pendiente")


def test_cancel_stops_the_reading(client, account, database, monkeypatch):
    reached, cancelled, rows_read = threading.Event(), threading.Event(), []

    def read(data, progress):
        def step(row, rows):
            reached.set()
            assert cancelled.wait(2)
            progress(row, rows)
            rows_read.append(row)

        return read_table(data, step)

    monkeypatch.setattr(import_reader, "read_table", read)
    send(client, bbva_xlsx())
    assert reached.wait(2)
    client.post("/import/1/cancel")
    cancelled.set()
    client.application.extensions["import_reader"].wait()
    assert rows_read == []
    # The next file is read as usual.
    assert summary(client, upload(client, bbva_xlsx()))["Nuevos"] == 3


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"%PDF-1.7", "Los PDF no se pueden importar."),
        (b"a;b\n1;2\n", "No se reconocen las columnas del archivo."),
    ],
    ids=["pdf", "no table"],
)
def test_a_file_that_cannot_be_read_is_explained(client, account, data, message):
    path = upload(client, data)
    page = text(client.get(path))
    assert message in page and "Subir otro archivo" in page and "data-poll" not in page
    assert "No se ha podido leer" in text(client.get("/import"))


def test_the_list_says_when_the_columns_are_missing(client, account):
    upload(client, UNKNOWN)
    assert "Faltan las columnas" in text(client.get("/import"))


def test_an_unexpected_fault_does_not_stop_the_queue(client, account, monkeypatch):
    def fail(*_arguments):
        raise RuntimeError("broken")

    with monkeypatch.context() as patch:
        patch.setattr(import_reader, "read_table", fail)
        assert import_reader.UNEXPECTED in text(client.get(upload(client, bbva_xlsx())))
    assert summary(client, upload(client, bbva_xlsx()))["Nuevos"] == 3


def waiting_draft(tmp_path, attempts=0):
    """Leave a file as a restart in the middle of the reading leaves it."""
    db.migrate(tmp_path / "finance.db")
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    imports.create_draft(connection, 1, "enero.xlsx", bbva_xlsx())
    connection.execute("UPDATE import_drafts SET attempts = ?", (attempts,))
    connection.close()


@pytest.mark.parametrize(
    ("attempts", "status", "error"), [(2, "ready", None), (3, "failed", import_reader.INTERRUPTED)]
)
def test_a_restart_reads_the_waiting_files(tmp_path, attempts, status, error):
    waiting_draft(tmp_path, attempts)
    create_app(tmp_path).extensions["import_reader"].wait()
    connection = db.connect(tmp_path / "finance.db")
    row = connection.execute("SELECT status, error, attempts FROM import_drafts").fetchone()
    assert tuple(row) == (status, error, 3)
    connection.close()


def test_progress_is_hidden_when_the_count_is_wrong(tmp_path):
    reader = ImportReader(tmp_path / "finance.db", tmp_path)
    reader._progress = (1, 4, 3)
    assert reader.progress(1) is None
    reader._progress = (1, 3, 3)
    assert reader.progress(1) == (3, 3)
    assert reader.progress(2) is None


@pytest.mark.parametrize(
    ("data", "rows"),
    [(bbva_xlsx(BBVA_ROWS * 10), 35), (trade_republic_csv(), 5)],
    ids=["xlsx", "csv"],
)
def test_the_progress_grows_to_the_last_row(data, rows):
    seen = []
    read_table(data, lambda row, total: seen.append((row, total)))
    assert len(seen) >= rows
    assert seen == sorted(seen)
    assert seen[-1] == (rows, rows)
    assert {total for _row, total in seen} == {rows}


def test_a_table_is_the_same_after_it_is_stored():
    day = datetime.date(2031, 2, 4)
    moment = datetime.datetime(2031, 2, 4, 10, 30)  # noqa: DTZ001 (Excel has no time zone)
    table = Table("XLSX", [["á", 1, -2.5, None, True, day, moment]])
    loaded = Table.load(table.dump())
    assert loaded == table
    assert [type(cell) for cell in loaded.rows[0]] == [type(cell) for cell in table.rows[0]]
    assert Table.load(Table("XLSX", [[datetime.time(10, 30)]]).dump()).rows == [["10:30:00"]]
    for data in (bbva_xlsx(), trade_republic_csv(), generic_xls([["Fecha"], [day]])):
        assert Table.load(read_table(data).dump()) == read_table(data)


def test_a_file_from_version_2_of_the_database_keeps_its_columns(tmp_path):
    db.migrate(tmp_path / "finance.db", db.MIGRATIONS[:2])
    layout = (
        '{"header_row": 0, "columns": {"booked_on": 0, "description": 1, "amount": 3}, '
        '"date_format": "%d/%m/%Y", "decimal_mark": ","}'
    )
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    connection.execute(
        "INSERT INTO import_drafts (account_id, filename, data, layout) VALUES (1, 'a.csv', ?, ?)",
        (UNKNOWN, layout),
    )
    create_app(tmp_path).extensions["import_reader"].wait()
    row = connection.execute("SELECT status, layout FROM import_drafts").fetchone()
    assert tuple(row) == ("ready", layout)
    connection.close()
