"""Files that an automation sends, without an account and without a person."""

import base64
import io
import json
import logging
from datetime import date

import pytest
from test_import import CHOICES, UNKNOWN, count, database, import_file, text

from app import db, import_reader, intake, intake_routes
from app.importers.duplicates import Stored
from app.importers.extract import ExtractRow
from app.importers.readers import Table
from app.ingress import is_internal
from app.intake import follows
from app.main import create_app
from app.options import Options, read_options
from conftest import INGRESS_PATH, new_app
from extracts import BBVA_ROWS, TRADE_REPUBLIC_ROWS, bbva_app_xlsx, bbva_xlsx, trade_republic_csv

__all__ = ["database"]  # fixture

TOKEN = "invented-token-0123456789"  # noqa: S105
URL = "/api/intake/extract"
BBVA_NEXT = [
    [None, "06/02/2031", "06/02/2031", "Cafe inventado", "Pago con tarjeta", -5, "EUR", 1090.21,
     "EUR", "CAFE INVENTADO"],
]  # fmt: skip


@pytest.fixture
def app(tmp_path):
    return new_app(tmp_path, intake_token=TOKEN)


@pytest.fixture
def accounts(client):
    client.post("/accounts", data={"name": "Común", "bank": "Banco Uno"})
    client.post("/accounts", data={"name": "Ahorro", "bank": "Banco Dos"})


def send(client, data, name="extracto.csv", token=TOKEN, address="172.30.32.1"):
    """Send a file as Home Assistant does, from its own address and without the ingress path."""
    return client.post(
        URL,
        json={"filename": name, "content": base64.b64encode(data).decode()},
        headers={"X-Intake-Token": token},
        environ_overrides={"REMOTE_ADDR": address, "HTTP_X_INGRESS_PATH": ""},
    )


def result(status, message, account=None, new=0, duplicates=0, errors=0):
    return {
        "status": status,
        "message": message,
        "account": account,
        "new": new,
        "duplicates": duplicates,
        "errors": errors,
    }


def unclear(name="extracto.csv"):
    return result("needs_review", f"No está claro de qué cuenta es «{name}». Elígela en Importar.")


def moved(rows, days):
    """The same rows some days later, with other bank ids."""
    return [row.replace("2031-02-0", f"2031-03-{days}").replace("-7000-", "-7001-") for row in rows]


def test_each_file_finds_its_account(client, accounts, database):
    clean = trade_republic_csv(total=False)
    import_file(client, bbva_xlsx(), account=1, name="a.xlsx")
    import_file(client, trade_republic_csv(TRADE_REPUBLIC_ROWS[2:], total=False), account=2)

    response = send(client, clean)
    assert response.status_code == 200
    assert response.json == result(
        "imported", "Ahorro: 2 nuevos, 1 repetido.", "Ahorro", new=2, duplicates=1
    )
    answer = send(client, bbva_xlsx(BBVA_NEXT + BBVA_ROWS)).json
    assert answer == result(
        "imported", "Común: 1 nuevo, 3 repetidos.", "Común", new=1, duplicates=3
    )
    found = "SELECT account_id, count(*) FROM transactions GROUP BY account_id"
    assert [tuple(row) for row in database.execute(found)] == [(1, 4), (2, 3)]
    assert count(database, "import_drafts") == 0
    assert "extracto.csv" in text(client.get("/imports/4"))


def test_the_same_file_again_adds_nothing(client, accounts, database):
    import_file(client, bbva_xlsx(), account=1)
    expected = result("imported", "Común: 0 nuevos, 3 repetidos.", "Común", duplicates=3)
    assert send(client, bbva_xlsx()).json == expected
    assert (count(database, "import_batches"), count(database, "import_drafts")) == (1, 0)


def test_the_extract_of_the_phone_app_adds_only_what_is_new(client, accounts, database):
    import_file(client, bbva_xlsx(), account=1)
    other_text = [
        BBVA_ROWS[0],
        [*BBVA_ROWS[1][:3], "Café", "Otro", *BBVA_ROWS[1][5:]],
        BBVA_ROWS[2],
    ]
    first = bbva_app_xlsx(other_text)
    # The header is new, so the user chooses the account once.
    assert send(client, first).json == unclear()
    client.post("/import/2/account", data={"account": "1"})
    page = text(client.get("/import/2"))
    assert "<dt>Nuevos</dt><dd><strong>0</strong>" in page
    assert "<dt>Ya importados</dt><dd>3</dd>" in page


def test_the_phone_app_format_is_known_after_one_import(client, accounts, database):
    import_file(client, bbva_xlsx(), account=1)
    import_file(client, bbva_app_xlsx([BBVA_NEXT[0], *BBVA_ROWS]), account=1)
    assert count(database, "transactions") == 4
    later = [[None, "07/02/2031", "07/02/2031", "Pan", "Pago con tarjeta", -1, "EUR", 1089.21,
              "EUR", ""]]  # fmt: skip
    answer = send(client, bbva_app_xlsx([*later, *BBVA_NEXT, *BBVA_ROWS])).json
    assert answer == result("imported", "Común: 1 nuevo, 4 repetidos.", "Común", 1, 4)
    # The file of the website still works after it.
    answer = send(client, bbva_xlsx([*later, *BBVA_NEXT, *BBVA_ROWS])).json
    assert answer == result("imported", "Común: 0 nuevos, 5 repetidos.", "Común", 0, 5)


def test_an_import_from_an_automation_can_be_undone(client, accounts, database):
    import_file(client, bbva_xlsx(), account=1)
    send(client, bbva_xlsx(BBVA_NEXT + BBVA_ROWS))
    assert client.post("/imports/2/undo").status_code == 303
    assert count(database, "transactions") == 3


def test_an_unknown_file_waits_for_its_account(client, accounts, database):
    assert send(client, bbva_xlsx(), "enero.xlsx").json == unclear("enero.xlsx")
    assert count(database, "transactions") == 0
    assert count(database, "import_drafts") == 1
    page = text(client.get("/import"))
    assert "<strong>Sin cuenta</strong><small>enero.xlsx</small><small>Falta la cuenta" in page
    assert client.get("/import/1/status").json["label"] == "Falta la cuenta"
    # Nothing can be imported before the account.
    for path in ("/import/1/confirm", "/import/1/columns"):
        assert client.post(path).headers["Location"] == f"{INGRESS_PATH}/import/1"

    page = text(client.get("/import/1"))
    assert "enero.xlsx" in page and "Común (Banco Uno)" in page
    for wrong in ("", "9"):
        response = client.post("/import/1/account", data={"account": wrong})
        assert response.status_code == 422
        assert "Elige la cuenta del extracto." in text(response)
    response = client.post("/import/1/account", data={"account": "2"})
    assert response.headers["Location"] == f"{INGRESS_PATH}/import/1"
    page = text(client.get("/import/1"))
    assert "<h2>Ahorro</h2>" in page and "<dt>Nuevos</dt><dd><strong>3</strong>" in page
    # The account does not change after that.
    client.post("/import/1/account", data={"account": "1"})
    assert database.execute("SELECT account_id FROM import_drafts").fetchone()[0] == 2
    assert client.post("/import/7/account").headers["Location"] == f"{INGRESS_PATH}/import"


def test_a_file_without_known_columns_asks_for_them_after_the_account(client, accounts):
    send(client, UNKNOWN)
    client.post("/import/1/account", data={"account": "1"})
    assert client.get("/import/1").headers["Location"] == f"{INGRESS_PATH}/import/1/columns"
    client.post("/import/1/columns", data=CHOICES)
    assert "<dt>Nuevos</dt><dd><strong>1</strong>" in text(client.get("/import/1"))


def test_the_chosen_account_gives_its_saved_columns(client, accounts, database):
    known = "Cuándo;Qué;Cuánto;Queda\n03/02/2031;Otra;-1,50;13,50\n".encode()
    for account in (1, 2):
        client.post("/import", data={"account": account, "file": (as_file(known), "a.csv")})
        client.application.extensions["import_reader"].wait()
        client.post(f"/import/{account}/columns", data=CHOICES)
        page = client.get(f"/import/{account}").get_data(as_text=True)
        plan = page.split('name="plan" value="')[1].split('"')[0]
        client.post(f"/import/{account}/confirm", data={"plan": plan})
    # Both accounts have the same last balance.
    assert send(client, UNKNOWN).json == unclear()
    client.post("/import/3/account", data={"account": "2"})
    assert "<dt>Nuevos</dt><dd><strong>1</strong>" in text(client.get("/import/3"))


def as_file(data):
    return io.BytesIO(data)


def test_the_balance_chooses_between_two_accounts_of_a_bank(client, accounts, database):
    other = [[*BBVA_ROWS[2][:5], 700, "EUR", 700, "EUR", "EMPRESA FALSA"]]
    import_file(client, bbva_xlsx(), account=1)
    import_file(client, bbva_xlsx(other), account=2)
    answer = send(client, bbva_xlsx(BBVA_NEXT)).json
    assert (answer["status"], answer["account"], answer["new"]) == ("imported", "Común", 1)
    follows_other = [[*BBVA_NEXT[0][:5], -5, "EUR", 695, "EUR", "CAFE INVENTADO"]]
    answer = send(client, bbva_xlsx(follows_other)).json
    assert (answer["status"], answer["account"], answer["new"]) == ("imported", "Ahorro", 1)
    follows_none = [[*BBVA_NEXT[0][:5], -5, "EUR", 1, "EUR", "CAFE INVENTADO"]]
    assert send(client, bbva_xlsx(follows_none)).json == unclear()


def test_a_balance_that_does_not_continue_is_a_doubt(client, accounts):
    import_file(client, bbva_xlsx(), account=1)
    gap = [[*BBVA_NEXT[0][:5], -5, "EUR", 1000, "EUR", "CAFE INVENTADO"]]
    assert send(client, bbva_xlsx(gap)).json == unclear()


def test_an_older_file_has_no_balance_to_compare(client, accounts):
    import_file(client, bbva_xlsx(BBVA_NEXT), account=1)
    older = [row for row in BBVA_ROWS if row[2] != "06/02/2031"]
    answer = send(client, bbva_xlsx(older)).json
    assert (answer["status"], answer["account"], answer["new"]) == ("imported", "Común", 3)


def test_a_new_month_without_balance_goes_to_the_only_account(client, accounts):
    import_file(client, trade_republic_csv(total=False), account=2)
    answer = send(client, trade_republic_csv(moved(TRADE_REPUBLIC_ROWS, 1), total=False)).json
    assert (answer["status"], answer["account"], answer["new"]) == ("imported", "Ahorro", 3)


def test_another_account_of_the_same_bank_is_a_doubt(client, accounts):
    import_file(client, trade_republic_csv(total=False), account=2)
    client.post("/accounts", data={"name": "Nueva", "bank": " banco DOS "})
    new_month = trade_republic_csv(moved(TRADE_REPUBLIC_ROWS, 1), total=False)
    assert send(client, new_month).json == unclear()
    # Repeated transactions remove the doubt.
    answer = send(client, trade_republic_csv(total=False)).json
    assert (answer["status"], answer["account"]) == ("imported", "Ahorro")


def test_two_accounts_with_the_same_file_are_a_doubt(client, accounts):
    data = trade_republic_csv(total=False)
    import_file(client, data, account=1)
    import_file(client, data, account=2)
    assert send(client, data).json == unclear()


def test_two_accounts_without_a_sign_are_a_doubt(client, accounts):
    import_file(client, trade_republic_csv(total=False), account=1)
    import_file(client, trade_republic_csv(moved(TRADE_REPUBLIC_ROWS, 1), total=False), account=2)
    later = [row.replace("2031-03-", "2031-04-") for row in moved(TRADE_REPUBLIC_ROWS, 1)]
    later = [row.replace("-7001-", "-7002-") for row in later]
    assert send(client, trade_republic_csv(later, total=False)).json == unclear()


def test_a_file_without_the_stored_transactions_of_its_days_is_a_doubt(client, accounts):
    import_file(client, trade_republic_csv(total=False), account=1)
    # From 1 to 4 February as well, and not one transaction is the same.
    other = [row.replace("-7000-", "-7001-") for row in TRADE_REPUBLIC_ROWS]
    assert send(client, trade_republic_csv(other, total=False)).json == unclear()


def test_a_row_with_an_error_waits_for_the_user(client, accounts, database):
    import_file(client, trade_republic_csv(TRADE_REPUBLIC_ROWS[1:], total=False), account=2)
    expected = result(
        "needs_review",
        "Ahorro: 1 fila con error. Revísalo en Importar.",
        "Ahorro",
        new=1,
        duplicates=2,
        errors=1,
    )
    assert send(client, trade_republic_csv()).json == expected
    assert count(database, "transactions") == 2
    assert "Fila 5: Falta la fecha." in text(client.get("/import/2"))


def test_a_file_without_transactions_waits_for_the_user(client, accounts, database):
    import_file(client, trade_republic_csv(total=False), account=2)
    message = "Ahorro: el archivo no tiene movimientos. Revísalo en Importar."
    assert send(client, trade_republic_csv([], total=False)).json == result(
        "needs_review", message, "Ahorro"
    )


def test_a_file_that_cannot_be_read(client, accounts):
    expected = result(
        "failed", "«a.pdf»: Los PDF no se pueden importar. Descarga el extracto en Excel o CSV."
    )
    assert send(client, b"%PDF-1.7", "a.pdf").json == expected
    page = text(client.get("/import/1"))
    assert "<h2>Sin cuenta</h2>" in page and "Los PDF no se pueden importar." in page


def test_a_repeated_file_waits_once(client, accounts, database):
    # An XLSX holds the time of its creation, so a second one can be a different file.
    data = bbva_xlsx()
    send(client, data, "uno.xlsx")
    send(client, UNKNOWN)
    send(client, data, "dos.xlsx")
    names = [row[0] for row in database.execute("SELECT filename FROM import_drafts ORDER BY id")]
    assert names == ["extracto.csv", "dos.xlsx"]


def test_an_unexpected_fault_saves_nothing(client, accounts, database, monkeypatch):
    import_file(client, bbva_xlsx(), account=1)

    def fail(*_arguments):
        raise OSError("disk full")

    monkeypatch.setattr("app.imports.store_file", fail)
    expected = result("failed", f"«extracto.csv»: {import_reader.UNEXPECTED}")
    assert send(client, bbva_xlsx(BBVA_NEXT)).json == expected
    assert (count(database, "transactions"), count(database, "import_batches")) == (3, 1)


def test_a_slow_file_answers_before_the_end(client, accounts, monkeypatch):
    monkeypatch.setattr(intake_routes, "WAIT_SECONDS", 0)
    monkeypatch.setattr("app.import_reader.ImportReader.wake", lambda _self: None)
    message = "Leyendo «extracto.csv». Verás el resultado en Importar."
    assert send(client, UNKNOWN).json == result("reading", message)


def test_a_restart_finishes_the_file(tmp_path, client, accounts, database, monkeypatch):
    import_file(client, bbva_xlsx(), account=1)
    monkeypatch.setattr(intake_routes, "WAIT_SECONDS", 0)
    with monkeypatch.context() as patch:
        patch.setattr("app.import_reader.ImportReader.wake", lambda _self: None)
        send(client, bbva_xlsx(BBVA_NEXT))
    create_app(tmp_path).extensions["import_reader"].wait()
    assert (count(database, "transactions"), count(database, "import_drafts")) == (4, 0)


@pytest.mark.parametrize("address", ["127.0.0.1", "172.30.34.1", "172.30.31.255", "192.0.2.10"])
def test_only_the_internal_network_reaches_the_intake(client, accounts, address):
    assert send(client, UNKNOWN, address=address).status_code == 403


@pytest.mark.parametrize("address", ["172.30.32.1", "172.30.33.254"])
def test_the_token_opens_nothing_else(client, accounts, address):
    assert send(client, UNKNOWN, address=address).status_code == 200
    options = {
        "environ_overrides": {"REMOTE_ADDR": address},
        "headers": {"X-Intake-Token": TOKEN},
    }
    for path in ("/", "/import/1", URL, "/static/app.css"):
        assert client.get(path, **options).status_code == 403


@pytest.mark.parametrize("token", ["", "wrong", TOKEN + "x", TOKEN[:-1], "ñ"])
def test_a_wrong_token_is_refused(client, accounts, database, token):
    response = send(client, UNKNOWN, token=token)
    assert response.status_code == 401
    assert response.json == result("failed", "El token no es correcto.")
    assert count(database, "import_drafts") == 0


@pytest.mark.parametrize("token", [None, ""])
def test_without_a_token_the_intake_does_not_exist(tmp_path, token):
    client = new_app(tmp_path, intake_token=token).test_client()
    for given in ("", TOKEN):
        assert send(client, UNKNOWN, token=given).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        "no json",
        "[]",
        "{}",
        '{"filename": "a.csv"}',
        '{"filename": 1, "content": "YQ=="}',
        '{"filename": " ", "content": "YQ=="}',
        '{"filename": "a.csv", "content": 1}',
        '{"filename": "a.csv", "content": ""}',
        '{"filename": "a.csv", "content": "?"}',
        '{"filename": "a.csv", "content": "YQ"}',
        '{"filename": "a.csv", "content": "YW?Jj"}',
        '{"filename": "a.csv", "content": "ñ"}',
    ],
)
def test_an_incomplete_request_is_refused(client, accounts, database, body):
    response = client.post(URL, data=body.encode(), headers={"X-Intake-Token": TOKEN})
    assert response.status_code == 400
    assert response.json == result("failed", "Falta el archivo o no está en base64.")
    assert count(database, "import_drafts") == 0


def test_the_content_type_does_not_matter(client, accounts):
    body = b'{"filename": "a.pdf", "content": "JVBERi0="}'
    response = client.post(URL, data=body, headers={"X-Intake-Token": TOKEN})
    assert (response.status_code, response.json["status"]) == (200, "failed")


def test_a_request_without_a_token_is_refused(client):
    assert client.post(URL, data=b"{}").status_code == 401


def test_an_address_that_is_not_one_is_outside():
    assert not is_internal("nonsense") and not is_internal(None)
    assert is_internal("172.30.32.0")


def euros(day, cents, balance=None, bank_id=None, line=0):
    return Stored(line, date(2031, 2, day), cents, "Compra", balance, bank_id)


def row(line, day, cents, balance=None):
    return ExtractRow(line, date(2031, 2, day), None, cents, balance, "Compra")


@pytest.mark.parametrize(
    ("rows", "stored", "expected"),
    [
        ([], [euros(1, 1)], None),
        ([row(1, 1, 1)], [], None),
        # Another transaction of the first or the last day proves nothing: a file can cut a day.
        ([row(1, 2, 5), row(2, 4, 5)], [euros(2, 1)], None),
        ([row(1, 2, 5), row(2, 4, 5)], [euros(4, 1)], None),
        ([row(1, 2, 5), row(2, 4, 5)], [euros(3, 1)], False),
        # As many repeated as absent is not enough.
        ([row(1, 2, 5), row(2, 4, 5)], [euros(2, 5), euros(3, 1, line=1)], False),
        # The balance continues on the same day or later.
        ([row(1, 2, 5, 15)], [euros(2, 1, 10)], True),
        ([row(1, 2, 5, 15)], [euros(1, 1, 10)], True),
        ([row(1, 2, 5, 15)], [euros(1, 1, 11)], False),
        ([row(1, 2, 5, 15)], [euros(1, 1)], None),
        ([row(1, 2, 5)], [euros(1, 1, 10)], None),
        # Only the last stored day and the first day of the file count.
        ([row(1, 3, 5, 15)], [euros(1, 1, 10), euros(2, 1, 11, line=1)], False),
        ([row(1, 3, 5, 99), row(2, 4, 5, 15)], [euros(1, 1, 10)], False),
    ],
)
def test_when_a_file_follows_the_stored_transactions(rows, stored, expected):
    assert follows(rows, stored) is expected


def test_the_currency_of_the_account_is_used(client, database):
    client.post("/accounts", data={"name": "Dólares", "bank": "Banco"})
    database.execute("UPDATE accounts SET currency = 'USD'")
    dollars = [row.replace("EUR", "USD") for row in TRADE_REPUBLIC_ROWS]
    import_file(client, trade_republic_csv(dollars[1:], total=False))
    answer = send(client, trade_republic_csv(dollars, total=False)).json
    assert (answer["status"], answer["new"], answer["duplicates"]) == ("imported", 1, 2)


def test_a_file_that_the_user_cancelled(client, accounts, database, tmp_path):
    outcome = intake.import_file(database, tmp_path, 9, Table("CSV", []), None)
    assert outcome == intake.Outcome("failed", "El archivo ya no está pendiente.")


def test_two_rows_with_an_error_are_counted(client, accounts):
    import_file(client, trade_republic_csv(total=False), account=1)
    bad = TRADE_REPUBLIC_ROWS[0].replace("-12.3", "x")
    answer = send(client, trade_republic_csv([bad, bad, *TRADE_REPUBLIC_ROWS], total=False)).json
    assert answer["message"] == "Común: 2 filas con error. Revísalo en Importar."


def test_the_name_and_the_content_are_cleaned():
    body = {"filename": " " + "x" * 130 + ".csv ", "content": "YW\nJj\r\n"}
    assert intake_routes.read_file(body) == ("x" * 116 + ".csv", b"abc")


@pytest.mark.parametrize(
    ("options", "token", "warned"),
    [
        (None, None, False),
        ({}, None, False),
        ({"intake_token": None}, None, False),
        ({"intake_token": "  "}, None, False),
        ({"intake_token": "x" * 19}, None, True),
        ({"intake_token": f" {'x' * 20} "}, "x" * 20, False),
    ],
)
def test_the_token_of_the_options(tmp_path, caplog, options, token, warned):
    path = tmp_path / "options.json"
    if options is not None:
        path.write_text(json.dumps(options))
    with caplog.at_level(logging.WARNING):
        assert read_options(path) == Options(intake_token=token)
    message = "The intake is off: intake_token needs at least 20 characters"
    assert caplog.messages == ([message] if warned else [])


def test_the_update_keeps_the_waiting_files(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, db.MIGRATIONS[:8])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    for name in ("a.csv", "b.csv"):
        connection.execute(
            "INSERT INTO import_drafts (account_id, filename, data, layout, created_at, status, "
            "attempts, content, error) VALUES (1, ?, x'01', 'l', '2031-01-01', 'failed', 2, 'c', "
            "'e')",
            (name,),
        )
    connection.execute("DELETE FROM import_drafts WHERE id = 2")
    before = [dict(row) for row in connection.execute("SELECT * FROM import_drafts")]
    assert len(before) == 1
    db.migrate(path)
    assert [dict(row) for row in connection.execute("SELECT * FROM import_drafts")] == before
    connection.execute("INSERT INTO import_drafts (filename, data) VALUES ('c.csv', x'01')")
    assert [row[0] for row in connection.execute("SELECT id FROM import_drafts")] == [1, 3]
    connection.execute("DELETE FROM accounts")
    assert [row[0] for row in connection.execute("SELECT id FROM import_drafts")] == [3]
    connection.close()
