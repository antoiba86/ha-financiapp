import re

import pytest
from test_import import text

from app import db, transactions
from app.categorise import classify_new
from app.dates import format_month
from conftest import INGRESS_PATH

ROWS = [
    (1, "2031-01-31", -100, "Enero común"),
    (1, "2031-02-01", -2000, "Primero de febrero"),
    (1, "2031-02-28", 50000, "Último de febrero"),
    (2, "2031-02-10", -300, "Febrero ahorro"),
    (2, "2029-12-05", 7, "Antiguo ahorro"),
]


@pytest.fixture
def stored(client, tmp_path):
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A'), ('Ahorro', 'B')")
    connection.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description) "
        "VALUES (?, ?, ?, ?)",
        ROWS,
    )
    classify_new(connection)
    connection.execute("UPDATE transactions SET merchant = raw_description")
    yield connection
    connection.close()


def names(page):
    return re.findall(r"<li><a [^>]*><span><strong>(.*?)</strong>", page)


def totals(page):
    return tuple(
        re.search(rf"<dt>{name}</dt><dd>(.*?)</dd>", page)[1]
        for name in ("Movimientos", "Ingresos", "Gastos")
    )


@pytest.mark.parametrize(
    ("query", "expected", "sums"),
    [
        ("", [2, 3, 1, 0, 4], ("5", "500,07 €", "-24,00 €")),
        ("?account=1", [2, 1, 0], ("3", "500,00 €", "-21,00 €")),
        ("?month=2031-02", [2, 3, 1], ("3", "500,00 €", "-23,00 €")),
        ("?account=2&month=2031-02", [3], ("1", "0,00 €", "-3,00 €")),
        # A bookmark with a deleted account or month still opens.
        ("?account=9&month=2020-01&page=x", [2, 3, 1, 0, 4], ("5", "500,07 €", "-24,00 €")),
        ("?account=%C2%B2&page=99", [2, 3, 1, 0, 4], ("5", "500,07 €", "-24,00 €")),
        ("?page=-1", [2, 3, 1, 0, 4], ("5", "500,07 €", "-24,00 €")),
    ],
)
def test_the_filters_choose_the_rows_and_the_totals(client, stored, query, expected, sums):
    page = text(client.get(f"/transactions{query}"))
    assert names(page) == [ROWS[index][3] for index in expected]
    assert totals(page) == sums


def test_the_form_remembers_the_filters(client, stored):
    page = text(client.get("/transactions?account=2&month=2031-02"))
    assert '<option value="2" selected>Ahorro</option>' in page
    assert '<option value="2031-02" selected>Febrero 2031</option>' in page
    assert page.count(" selected>") == 2
    assert "Filtrar<small>Ahorro · Febrero 2031 · Todas las categorías</small>" in page
    page = text(client.get("/transactions?category=none"))
    assert "Filtrar<small>Todas las cuentas · Todas las fechas · Sin categoría</small>" in page
    months = re.findall(r'<option value="(\d{4}-\d\d)"', page)
    assert months == ["2031-02", "2031-01", "2029-12"]


def test_a_month_without_transactions_in_the_account(client, stored):
    page = text(client.get("/transactions?account=2&month=2031-01"))
    assert "No hay movimientos con estos filtros." in page
    assert totals(page) == ("0", "0,00 €", "0,00 €")


def test_the_account_is_named_only_when_all_are_shown(client, stored):
    together = text(client.get("/transactions"))
    assert "<small>10/02/2031 · Sin categoría</small><small>Ahorro</small>" in together
    one = text(client.get("/transactions?account=2"))
    assert "<small>Ahorro</small>" not in one


def test_the_pages_keep_the_filters_and_reach_every_row(client, stored, monkeypatch):
    monkeypatch.setattr("app.category_routes.PAGE_SIZE", 2)
    monkeypatch.setattr(transactions, "PAGE_SIZE", 2)
    first = text(client.get("/transactions?account=1"))
    assert names(first) == [ROWS[2][3], ROWS[1][3]]
    assert "Página 1 de 2" in first and "Más recientes" not in first
    older = f'href="{INGRESS_PATH}/transactions?page=2&amp;account=1">Más antiguos</a>'
    assert older in first
    second = text(client.get("/transactions?account=1&page=2"))
    assert names(second) == [ROWS[0][3]]
    assert "Más recientes" in second and "Más antiguos" not in second
    # The totals are for every page.
    assert totals(second) == totals(first) == ("3", "500,00 €", "-21,00 €")


def test_one_page_has_no_page_links(client, stored):
    assert "Página" not in text(client.get("/transactions"))


def test_an_account_on_the_home_page_opens_its_transactions(client, stored):
    assert f'href="{INGRESS_PATH}/transactions?account=2"' in text(client.get("/"))


def test_format_month():
    assert (format_month("2031-01"), format_month("2029-12")) == ("Enero 2031", "Diciembre 2029")
