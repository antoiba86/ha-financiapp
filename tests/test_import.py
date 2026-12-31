import io
import re
import sqlite3

import pytest

from app import db, imports
from app.main import create_app
from conftest import INGRESS_PATH
from extracts import BBVA_ROWS, TRADE_REPUBLIC_ROWS, bbva_xlsx, trade_republic_csv

UNKNOWN = "Cuándo;Qué;Cuánto;Queda\n04/02/2031;Compra;-3,50;10,00\n".encode()
CHOICES = {
    "header": "0",
    "booked_on": "0",
    "description": "1",
    "amount": "2",
    "balance": "3",
    "date_format": "%d/%m/%Y",
    "decimal_mark": ",",
}


@pytest.fixture
def account(client):
    client.post("/accounts", data={"name": "Común", "bank": "Banco"})
    return 1


@pytest.fixture
def database(tmp_path, app):
    connection = db.connect(tmp_path / "finance.db")
    yield connection
    connection.close()


def upload(client, data, account=1, name="extracto.csv"):
    """Upload a file, wait until it is read, and return the path of the page that opens."""
    response = client.post("/import", data={"account": account, "file": (io.BytesIO(data), name)})
    assert response.status_code == 303, text(response)
    client.application.extensions["import_reader"].wait()
    path = response.headers["Location"]
    path = client.get(path.removeprefix(INGRESS_PATH)).headers.get("Location", path)
    return path.removeprefix(INGRESS_PATH)


def text(response):
    return " ".join(response.get_data(as_text=True).replace("\N{NO-BREAK SPACE}", " ").split())


def summary(client, path):
    page = text(client.get(path))
    return {
        name: int(re.search(rf"<dt>{name}</dt><dd>(?:<strong>)?(\d+)", page)[1])
        for name in ("Nuevos", "Ya importados", "Con error")
    }


def confirm(client, path, include=()):
    plan = re.search(r'name="plan" value="(\w+)"', text(client.get(path)))[1]
    return client.post(f"{path}/confirm", data={"plan": plan, "include": list(include)})


def import_file(client, data, **options):
    path = upload(client, data, **options)
    response = confirm(client, path)
    assert response.status_code == 303, text(response)
    return response.headers["Location"].removeprefix(INGRESS_PATH)


def amounts(database):
    return [row[0] for row in database.execute("SELECT amount_cents FROM transactions ORDER BY id")]


def count(database, table):
    return database.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_nothing_is_saved_before_the_user_confirms(client, account, database, tmp_path):
    path = upload(client, bbva_xlsx())
    assert summary(client, path) == {"Nuevos": 3, "Ya importados": 0, "Con error": 0}
    assert count(database, "transactions") == count(database, "import_profiles") == 0
    assert list((tmp_path / "files").iterdir()) == []
    assert confirm(client, path).headers["Location"] == INGRESS_PATH + "/imports/1"
    assert amounts(database) == [-250, -250, 110000]
    assert count(database, "import_drafts") == 0
    (file,) = (tmp_path / "files").iterdir()
    assert file.suffix == ".xlsx"


def test_a_transaction_keeps_what_the_bank_gave(client, account, database):
    import_file(client, trade_republic_csv())
    rows = [dict(row) for row in database.execute("SELECT * FROM transactions ORDER BY id")]
    assert rows[0] == {
        "id": 1,
        "account_id": 1,
        "batch_id": 1,
        "booked_on": "2031-02-04",
        "value_on": None,
        "amount_cents": -1230,
        "balance_cents": None,
        "raw_description": "TIENDA FALSA",
        "bank_id": "00000000-0000-7000-8000-000000000001",
        "bank_type": "CARD_TRANSACTION",
        "bank_name": "TIENDA FALSA",
        "mcc": "5411",
        "fee_cents": 0,
        "tax_cents": 0,
        "merchant": "Tienda Falsa",
        "type": "normal",
        "category_id": 1,
        "category_source": "bank",
        "rule_id": None,
        "bank_merchant": "Tienda Falsa",
        "own_name": None,
        "name_rule_id": None,
        "repeats": None,
        "product": None,
    }
    # 5.25 of interest less 1.00 of tax is the money that arrived.
    assert (rows[2]["amount_cents"], rows[2]["tax_cents"]) == (425, -100)
    # Nobody knows yet if the amount includes the fee, so it stays apart.
    assert (rows[1]["amount_cents"], rows[1]["fee_cents"]) == (-1000, -100)


def test_a_fee_is_shown_and_not_added(client, account):
    page = text(client.get(upload(client, trade_republic_csv())))
    assert "El archivo trae -1,00 € de comisiones aparte." in page
    assert "<dt>Entradas nuevas</dt><dd>4,25 €</dd>" in page
    assert "<dt>Salidas nuevas</dt><dd>-22,30 €</dd>" in page
    assert "Fila 5: Falta la fecha." in page


@pytest.mark.parametrize("data", [bbva_xlsx(), trade_republic_csv()], ids=["bbva", "tr"])
def test_the_same_file_twice_adds_nothing(client, account, database, data):
    import_file(client, data)
    before = amounts(database)
    path = upload(client, data)
    assert summary(client, path) | {"Con error": 0} == {
        "Nuevos": 0,
        "Ya importados": 3,
        "Con error": 0,
    }
    response = confirm(client, path)
    assert response.status_code == 422
    assert "No hay nada que importar." in text(response)
    assert amounts(database) == before


def test_overlapping_extracts_give_the_correct_total(client, account, database):
    import_file(client, bbva_xlsx(BBVA_ROWS[1:]))
    path = upload(client, bbva_xlsx(BBVA_ROWS))
    assert summary(client, path) == {"Nuevos": 1, "Ya importados": 2, "Con error": 0}
    detail = confirm(client, path).headers["Location"].removeprefix(INGRESS_PATH)
    assert "1 movimiento, 2 repetidos" in text(client.get(detail))
    assert sum(amounts(database)) == 109500


def test_each_account_has_its_own_transactions(client, account, database):
    client.post("/accounts", data={"name": "Ahorro", "bank": "Banco"})
    import_file(client, bbva_xlsx())
    path = upload(client, bbva_xlsx(), account=2)
    assert summary(client, path)["Nuevos"] == 3
    # The same format in another account can be a mistake. It is said once.
    assert "Este formato lo usas en «Común»" in text(client.get(path))
    confirm(client, path)
    assert "Este formato lo usas" not in text(client.get(upload(client, bbva_xlsx(), account=2)))


def test_the_user_can_import_a_row_marked_as_duplicate(client, account, database):
    import_file(client, bbva_xlsx())
    path = upload(client, bbva_xlsx())
    # Line 99 is not a duplicate, so it is ignored.
    assert confirm(client, path, include=[7, 99]).status_code == 303
    assert amounts(database) == [-250, -250, 110000, -250]
    skipped = "SELECT transaction_id FROM import_skips ORDER BY 1"
    assert [row[0] for row in database.execute(skipped)] == [1, 3]


def test_a_plan_that_changed_must_be_checked_again(client, account, database):
    first, second = upload(client, bbva_xlsx()), upload(client, bbva_xlsx())
    plan = re.search(r'name="plan" value="(\w+)"', text(client.get(second)))[1]
    confirm(client, first)
    response = client.post(f"{second}/confirm", data={"plan": plan})
    assert response.status_code == 409
    assert "Algo ha cambiado desde que abriste esta página." in text(response)
    assert count(database, "transactions") == 3


def test_a_second_tap_on_confirm_changes_nothing(client, account, database):
    path = upload(client, bbva_xlsx())
    confirm(client, path)
    late = [client.post(f"{path}/confirm"), client.get(path), client.get(f"{path}/columns")]
    for response in late:
        assert response.headers["Location"] == INGRESS_PATH + "/import"
    assert client.post(f"{path}/columns").headers["Location"] == INGRESS_PATH + "/import"
    assert count(database, "import_batches") == 1


def test_cancel_removes_the_draft(client, account, database):
    path = upload(client, bbva_xlsx())
    assert count(database, "import_drafts") == 1
    assert client.post(f"{path}/cancel").status_code == 303
    assert count(database, "import_drafts") == 0


def test_an_upload_removes_old_drafts(client, account, database):
    upload(client, bbva_xlsx())
    upload(client, bbva_xlsx())
    database.execute("UPDATE import_drafts SET created_at = '2020-01-01T00:00:00Z' WHERE id = 1")
    upload(client, bbva_xlsx())
    assert [row[0] for row in database.execute("SELECT id FROM import_drafts")] == [2, 3]


def test_undo_removes_everything_from_the_import(client, account, database, tmp_path):
    import_file(client, trade_republic_csv())
    detail = import_file(client, bbva_xlsx())
    assert "Se eliminarán sus 3 movimientos." in text(client.get(detail))
    assert client.post(f"{detail}/undo").status_code == 303
    assert amounts(database) == [-1230, -1000, 425]
    assert [file.suffix for file in (tmp_path / "files").iterdir()] == [".csv"]
    assert client.get(detail).status_code == client.post(f"{detail}/undo").status_code == 404


def test_undo_keeps_a_file_that_another_import_uses(client, account, tmp_path):
    client.post("/accounts", data={"name": "Ahorro", "bank": "Banco"})
    data = bbva_xlsx()
    first = import_file(client, data)
    second = import_file(client, data, account=2)
    client.post(f"{first}/undo")
    assert len(list((tmp_path / "files").iterdir())) == 1
    client.post(f"{second}/undo")
    assert list((tmp_path / "files").iterdir()) == []


def test_undo_warns_when_a_later_import_skipped_its_rows(client, account, database):
    first = import_file(client, bbva_xlsx(BBVA_ROWS[1:]), name="enero.xlsx")
    second = import_file(client, bbva_xlsx(BBVA_ROWS), name="febrero.xlsx")
    page = text(client.get(first))
    assert "Estas importaciones se saltaron movimientos porque ya estaban aquí." in page
    assert re.search(r"<li>febrero\.xlsx \(\d\d/\d\d/\d{4}\): 2 movimientos</li>", page)
    assert "se saltaron" not in text(client.get(second))
    client.post(f"{first}/undo")
    # The advice works: the same file again brings the lost rows back.
    assert summary(client, upload(client, bbva_xlsx(BBVA_ROWS)))["Nuevos"] == 2


def test_a_failed_save_leaves_nothing_behind(client, account, database, monkeypatch):
    def fail(*_arguments):
        raise OSError("disk full")

    path = upload(client, bbva_xlsx())
    monkeypatch.setattr(imports, "_store_file", fail)
    client.application.config["PROPAGATE_EXCEPTIONS"] = False
    assert confirm(client, path).status_code == 500
    assert count(database, "transactions") == count(database, "import_batches") == 0
    assert count(database, "import_drafts") == 1


def test_an_unknown_file_asks_for_the_columns_once(client, account, database):
    path = upload(client, UNKNOWN)
    assert path == "/import/1/columns"
    assert client.get("/import/1").headers["Location"] == INGRESS_PATH + path
    page = text(client.get(path))
    assert "No reconocemos este archivo. Indica qué hay en cada columna." in page
    assert "Fila 1: Cuándo, Qué, Cuánto, Queda" in page
    assert "C · Cuánto · -3,50" in page
    assert client.post(path, data=CHOICES).headers["Location"] == INGRESS_PATH + "/import/1"
    confirm(client, "/import/1")
    row = database.execute("SELECT amount_cents, balance_cents, raw_description FROM transactions")
    assert tuple(row.fetchone()) == (-350, 1000, "Compra")
    # The next file has two more rows on top, and the saved columns still fit.
    longer = b"Extracto;;;\nGenerado hoy;;;\n" + UNKNOWN + b"05/02/2031;Otra;-1,00;9,00\n"
    path = upload(client, longer)
    assert path == "/import/2"
    assert summary(client, path) == {"Nuevos": 1, "Ya importados": 1, "Con error": 0}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"header": "7"}, "Elige la fila con los nombres de las columnas."),
        ({"amount": ""}, "Elige la fecha, el concepto y el importe (o el cargo y el abono)."),
        ({"amount": "9"}, "Elige la fecha, el concepto y el importe (o el cargo y el abono)."),
        ({"balance": "2"}, "Has elegido la misma columna para dos datos."),
        ({"date_format": "%x"}, "Elige el formato de la fecha."),
        ({"decimal_mark": ""}, "Elige si los decimales van con coma o con punto."),
    ],
)
def test_wrong_columns_are_explained(client, account, change, message):
    path = upload(client, UNKNOWN)
    response = client.post(path, data=CHOICES | change)
    assert response.status_code == 422
    assert message in text(response)
    assert '<option value="1" selected>B · Qué · Compra</option>' in text(response)


def test_debit_and_credit_columns_can_be_assigned(client, account, database):
    data = b"Uno;Dos;Tres;Cuatro\n04/02/2031;A;5,00;\n04/02/2031;B;;7,00\n"
    path = upload(client, data)
    choices = CHOICES | {"amount": "", "balance": "", "debit": "2", "credit": "3"}
    assert client.post(path, data=choices).status_code == 303
    confirm(client, "/import/1")
    assert amounts(database) == [-500, 700]


def test_ambiguous_amounts_ask_for_the_decimal_mark(client, account):
    data = b"Fecha;Concepto;Importe\n04/02/2031;A;1.234\n"
    path = upload(client, data)
    page = text(client.get(path))
    assert "No está claro si los importes usan coma o punto para los decimales." in page
    assert '<option value="" selected' not in page
    choices = CHOICES | {"balance": "", "decimal_mark": "."}
    client.post(path, data=choices)
    # With a point as the decimal mark, 1.234 has three decimals.
    assert "Importe: tiene más de dos decimales." in text(client.get("/import/1"))
    client.post(path, data=choices | {"decimal_mark": ","})
    assert "1.234,00 €" in text(client.get("/import/1"))


def test_the_columns_can_be_corrected_after_the_preview(client, account):
    path = upload(client, bbva_xlsx())
    page = text(client.get(f"{path}/columns"))
    assert '<option value="4" selected>Fila 5: F.Valor, Fecha, Concepto, Movimiento' in page
    assert '<option value="2" selected>C · Fecha · 04/02/2031</option>' in page
    # Another header row gives other columns.
    assert "C · 04/02/2031 · 04/02/2031" in text(client.get(f"{path}/columns?header=5"))


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"file": (b"", "")}, "Elige un archivo."),
        ({"account": "9"}, "Elige la cuenta del extracto."),
        ({"account": ""}, "Elige la cuenta del extracto."),
    ],
    ids=["no file", "wrong account", "no account"],
)
def test_a_bad_upload_is_explained(client, account, database, form, message):
    form = {"account": "1", "file": (UNKNOWN, "a.csv")} | form
    content, name = form["file"]
    response = client.post("/import", data=form | {"file": (io.BytesIO(content), name)})
    assert response.status_code == 422
    assert message in text(response)
    assert count(database, "import_drafts") == 0


def test_an_account_with_transactions_cannot_be_deleted(client, account, database):
    detail = import_file(client, bbva_xlsx())
    response = client.post("/accounts/1/delete")
    assert response.status_code == 409
    assert "Esta cuenta tiene movimientos." in text(response)
    client.post(f"{detail}/undo")
    assert client.post("/accounts/1/delete").status_code == 303
    assert count(database, "import_profiles") == 0


def test_the_bank_text_is_escaped(client, account):
    data = b"Fecha;Concepto;Importe\n04/02/2031;<script>x</script>;1,00\n"
    path = upload(client, data, name="<b>.csv")
    detail_pages = [path, f"{path}/columns"]
    for page in detail_pages:
        assert "<script>" not in text(client.get(page))
        assert "<b>.csv" not in text(client.get(page))
    detail = confirm(client, path).headers["Location"].removeprefix(INGRESS_PATH)
    for page in (detail, "/import", "/transactions"):
        assert "<script>" not in text(client.get(page))
        assert "<b>.csv" not in text(client.get(page))


def test_every_import_page_keeps_the_ingress_prefix(client, account):
    detail = import_file(client, bbva_xlsx())
    path = upload(client, trade_republic_csv(TRADE_REPUBLIC_ROWS))
    for page in (detail, path, f"{path}/columns", "/import", "/transactions"):
        urls = re.findall(r'(?:href|src|action)="([^"]*)"', text(client.get(page)))
        assert len(urls) > 7
        assert [url for url in urls if not url.startswith(INGRESS_PATH + "/")] == []


def test_transactions_survive_a_restart(client, account, tmp_path):
    import_file(client, bbva_xlsx())
    page = text(create_app(tmp_path, allowed_ip=None).test_client().get("/transactions"))
    assert "Nómina" in page and "1.100,00 €" in page


def test_version_1_of_the_database_gets_the_new_tables(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, db.MIGRATIONS[:1])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    assert db.migrate(path) == len(db.MIGRATIONS)
    assert connection.execute("SELECT name FROM accounts").fetchone()[0] == "Común"
    with pytest.raises(sqlite3.IntegrityError):
        connection.execute(
            "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description) "
            "VALUES (9, '2031-02-04', 1, 'x')"
        )
    connection.close()


def test_the_balance_and_the_bank_id_decide_what_is_new(client, account, database):
    # Equal purchases on the same day, with other balances or other ids, are not duplicates.
    import_file(client, bbva_xlsx(BBVA_ROWS[1:2]))
    other = [*BBVA_ROWS[0]]
    other[1], other[7] = BBVA_ROWS[1][1], 500.0
    assert summary(client, upload(client, bbva_xlsx([other])))["Nuevos"] == 1
    import_file(client, trade_republic_csv(TRADE_REPUBLIC_ROWS[:1], total=False))
    twin = TRADE_REPUBLIC_ROWS[0].replace("000000000001", "000000000009")
    path = upload(client, trade_republic_csv([twin], total=False))
    assert summary(client, path)["Nuevos"] == 1


def test_the_preview_shows_the_dates_and_the_list_shows_the_import(client, account):
    path = upload(client, bbva_xlsx(), name="enero.xlsx")
    assert "enero.xlsx · del 01/02/2031 al 04/02/2031" in text(client.get(path))
    confirm(client, path)
    page = text(client.get("/import"))
    assert "<small>enero.xlsx</small><small>3 movimientos</small>" in page


def test_the_columns_page_remembers_the_choices(client, account):
    path = upload(client, UNKNOWN)
    client.post(path, data=CHOICES | {"date_format": "%d.%m.%Y", "decimal_mark": "."})
    page = text(client.get(path))
    for option in (
        '"0" selected>A · Cuándo',
        '"2" selected>C · Cuánto',
        '"%d.%m.%Y" selected',
        '"." selected',
    ):
        assert option in page
    # A refused form keeps the choices too.
    wrong = CHOICES | {"amount": "", "date_format": "%Y-%m-%d", "decimal_mark": "."}
    page = text(client.post(path, data=wrong))
    assert '"%Y-%m-%d" selected' in page and '"." selected' in page


def test_the_amount_column_wins_over_debit_and_credit(client, account, database):
    path = upload(client, UNKNOWN)
    choices = CHOICES | {"debit": "2", "credit": "2"}
    assert client.post(path, data=choices).status_code == 303
    saved = database.execute("SELECT layout FROM import_drafts").fetchone()[0]
    assert "debit" not in saved and "credit" not in saved


def test_a_long_cell_is_shortened(client, account):
    page = text(client.get(upload(client, UNKNOWN.replace(b"Compra", b"x" * 31))))
    assert f"B · Qué · {'x' * 29}…<" in page
    page = text(client.get(upload(client, UNKNOWN.replace(b"Compra", b"x" * 30))))
    assert f"B · Qué · {'x' * 30}<" in page


def test_undo_works_when_the_file_is_gone(client, account, tmp_path):
    detail = import_file(client, bbva_xlsx())
    for file in (tmp_path / "files").iterdir():
        file.unlink()
    assert client.post(f"{detail}/undo").status_code == 303
