import csv
import io
import re
from datetime import date

import pytest
from test_import import text
from test_transactions import names

from app import categorise, dates, db
from app.categorise import Target, classify_new
from app.periods import (
    MonthRule,
    format_days,
    format_period,
    join_months,
    shift_month,
    split_months,
)
from app.reports import Bar, Trend, make_bars, spark_path, spending_and_income
from app.transactions import _csv_amount, _csv_text
from conftest import INGRESS_PATH

TODAY = date(2031, 3, 20)


@pytest.fixture
def database(client, tmp_path, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: TODAY)
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A'), ('Ahorro', 'B')")
    yield connection
    connection.close()


def add(connection, day, cents, description="Tienda falsa", account=1):
    connection.execute(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description) "
        "VALUES (?, ?, ?, ?)",
        (account, day, cents, description),
    )
    classify_new(connection)


def home(client, month=None):
    return text(client.get("/" + (f"?month={month}" if month else "")))


def heading(page):
    return re.search(r'<div class="period">.*?<h2>(.*?)</h2>', page)[1]


def hero(page):
    return figure(page, "Gastos")


def chips(page):
    """Return the period of each button, and whether it is the chosen one, by its text."""
    found = re.findall(r'<a href="[^"]*/\?month=([^"]*)"( aria-current="true")?>(.*?)</a>', page)
    return {name: (period, bool(chosen)) for period, chosen, name in found}


def figure(page, name):
    """Return the amount of one of the figures at the top."""
    return re.search(rf"<span>{name}</span><strong>(.*?)</strong>", page)[1]


def bars(page):
    """Return the name, the amount, the width and the link of each bar."""
    return re.findall(
        rf'<li><a href="{INGRESS_PATH}([^"]*)"> <span class="bar-text"><span>(.*?)</span>'
        r'<span class="amount">(.*?)</span></span> <svg.*?'
        r'<rect width="(\d+)%" height="100%" rx="4"/>',
        page,
    )


def test_periods():
    assert MonthRule().dates("2028-02", TODAY) == ("2028-02-01", "2028-02-29")
    assert MonthRule().dates("2030", TODAY) == ("2030-01-01", "2030-12-31")
    assert MonthRule().dates("3m", TODAY) == ("2031-01-01", "2031-03-31")
    assert MonthRule().dates("12m", TODAY) == ("2030-04-01", "2031-03-31")
    assert (shift_month("2031-01", -1), shift_month("2030-12", 1)) == ("2030-12", "2031-01")
    assert shift_month("2031-03", -14) == "2030-01"
    assert [format_period(item) for item in ("6m", "2030", "2031-01")] == [
        "Últimos 6 meses",
        "Año 2030",
        "Enero 2031",
    ]


def test_some_months_as_a_period():
    assert join_months("2031-02", "2030-11") == "2030-11..2031-02"
    assert join_months("2031-02", "2031-02") == "2031-02"
    assert split_months("2030-11..2031-02") == ("2030-11", "2031-02")
    wrong_periods = (
        "2031-02",
        "2031-02..2031-02",
        "2031-03..2031-02",
        "2031-01..2031-13",
        "2031-00..2031-01",
        "1999-01..2031-01",
        "2031-01..2031-02x",
        "3m",
        "",
    )
    for wrong in wrong_periods:
        assert split_months(wrong) is None
    assert MonthRule().dates("2030-11..2031-02", TODAY) == ("2030-11-01", "2031-02-28")
    assert MonthRule(27).dates("2030-11..2031-02", TODAY) == ("2030-10-27", "2031-02-26")
    assert format_period("2031-02..2031-09") == "Febrero a septiembre 2031"
    assert format_period("2030-11..2031-02") == "Noviembre 2030 a febrero 2031"


def test_format_days():
    first = date(2031, 2, 1)
    assert format_days(first, date(2031, 3, 2)) == "del 1 de febrero al 2 de marzo"
    assert format_days(first, date(2031, 2, 27)) == "del 1 al 27 de febrero"
    assert format_days(first, first) == "el 1 de febrero"


def test_make_bars():
    rows = [("1", "A", 3000), ("2", "B", 1000), ("3", "C", -500)]
    assert [(bar.width, bar.share) for bar in make_bars(rows)] == [(100, 86), (33, 29), (0, 0)]
    assert [(bar.width, bar.share) for bar in make_bars([("1", "A", -5)])] == [(0, 0)]
    assert make_bars([]) == []
    # One cent is the smallest whole, and a zero beside it gets no bar.
    assert make_bars([("1", "A", 1), ("2", "B", 0)]) == [
        Bar("1", "A", 1, 100, 100),
        Bar("2", "B", 0, 0, 0),
    ]
    # Refunds as large as the spending leave a total of zero, so no share exists.
    assert [(bar.width, bar.share) for bar in make_bars([("1", "A", 5), ("2", "B", -5)])] == [
        (100, 0),
        (0, 0),
    ]


def test_the_line_of_a_figure():
    assert spark_path([0, 50, 100]) == "M0 32L50 17L100 2"
    assert spark_path([-10, -20]) == "M0 2L100 32"
    assert spark_path([5, 5]) == "M0 17L100 17"


def test_the_months_of_a_line():
    assert Trend("2030-07", "2030-11", [], []).months == "De julio a noviembre"
    assert Trend("2030-11", "2031-02", [], []).months == "De noviembre 2030 a febrero 2031"
    assert Trend("2030-07", "2030-08", [100, 5], [30, 7]).saved == [-70, 2]


def test_the_line_has_only_complete_months(database):
    def trend(first, last):
        return spending_and_income(database, first, last, MonthRule(), "2031-03")

    assert trend("2030-10", "2031-03") is None
    add(database, "2031-03-01", -900)
    add(database, "2031-02-28", -200)
    # One complete month is not a line.
    assert trend("2030-10", "2031-03") is None
    add(database, "2030-12-01", -100)
    add(database, "2030-12-02", 5000, "Abono de nómina")
    # January has no transactions, and there is nothing before December.
    assert trend("2030-10", "2031-03") == Trend("2030-12", "2031-02", [100, 0, 200], [5000, 0, 0])
    assert trend("2031-01", "2031-02") is None
    assert trend("2030-12", "2031-01") == Trend("2030-12", "2031-01", [100, 0], [5000, 0])


def test_the_figures_have_a_line_and_a_change(client, database):
    for day, cents in (("2030-08-01", -100), ("2030-09-01", -300), ("2031-02-05", -400)):
        add(database, day, cents)
    add(database, "2031-02-06", 1000, "Abono de nómina")
    page = home(client, "2031-02")
    # Six months end in February, so August is not in the line.
    assert page.count("<small>De septiembre 2030 a febrero 2031</small>") == 3
    assert '<path d="M0 10L20 32L40 32L60 32L80 32L100 2"/>' in page
    assert page.count("Lo mismo que") == 0 and " que en enero" not in page
    add(database, "2031-03-05", -300)
    add(database, "2031-03-06", 900, "Abono de nómina")
    page = home(client)
    changes = re.findall(r'<small class="(success|warning)">(.*?)</small>', page)
    days = "que del 1 al 6 de febrero"
    assert changes == [
        ("success", f"▼ 1,00 € menos {days}"),
        ("warning", f"▼ 1,00 € menos {days}"),
    ]
    assert f"<small>Lo mismo {days}</small>" in page
    add(database, "2031-03-06", -500)
    page = home(client)
    assert f'<small class="warning">▲ 4,00 € más {days}</small>' in page
    assert f'<small class="warning">▼ 5,00 € menos {days}</small>' in page


def test_the_arrows_and_the_period(client, database):
    for day in ("2031-01-10", "2031-02-10", "2031-04-10"):
        add(database, day, -1000)
    # April is in the future, so the page opens the month of today only when it has transactions.
    assert heading(home(client)) == "Abril 2031"
    add(database, "2031-03-10", -1000)
    page = home(client)
    assert heading(page) == "Marzo 2031"
    arrows = re.findall(r'<a class="arrow" href="[^"]*month=([^"]*)" aria-label="(.*?)"', page)
    assert arrows == [("2031-02", "Febrero 2031"), ("2031-04", "Abril 2031")]
    # A normal month needs no dates.
    assert "Del 01/03/2031" not in page
    assert page.count('<svg viewBox="0 0 100 34" preserveAspectRatio="none"') == 3


def test_the_first_steps(client, tmp_path):
    assert "Empieza por tus cuentas" in home(client)
    client.post("/accounts", data={"name": "Común", "bank": "A"})
    page = home(client)
    assert "Importa tu primer extracto" in page and "Añadir saldo" in page


def test_the_month(client, database):
    add(database, "2031-03-02", -5000, "Mercadona")
    add(database, "2031-03-03", 1000, "Mercadona")
    add(database, "2031-03-04", -1000)
    add(database, "2031-03-05", 200000, "Abono de nómina")
    add(database, "2031-03-06", -6000, "Ret. efectivo a debito")
    add(database, "2031-03-07", -9000, "Transferencia realizada | Traspaso entre cuentas")
    assert hero(home(client)) == "200,00 €"
    client.post("/transactions/6", data={"target": "transfer"})
    page = home(client)
    assert heading(page) == "Marzo 2031"
    assert hero(page) == "110,00 €"
    assert figure(page, "Ingresos") == "2.000,00 €"
    assert figure(page, "Ingresos menos gastos") == "1.890,00 €"
    # Cash has its own bar, and a refund makes the bar of its category smaller.
    month = "/transactions?month=2031-03&amp;category="
    assert bars(page) == [
        (f"{month}cash", "Efectivo sacado", "60,00 €", "100"),
        (f"{month}1", "Supermercado", "40,00 €", "67"),
        (f"{month}none", "Sin categoría", "10,00 €", "17"),
    ]
    assert "<small>55 % de los gastos</small>" in page
    assert "Gastos por mes" not in page
    assert "1 movimiento sin categoría" in page
    assert "Ver todos (6)" in page
    recent = page[page.index("Últimos movimientos") :]
    assert recent.count("/transactions/") == 5
    assert "Mercadona" in recent and "02/03/2031" not in recent
    assert "<small>A · hasta el 07/03/2031</small>" in page and "<small>B</small>" in page


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        (-3000, "20,00 € más que del 1 al 10 de febrero"),
        (-9000, "40,00 € menos que del 1 al 10 de febrero"),
        (-5000, "Lo mismo que del 1 al 10 de febrero"),
    ],
)
def test_this_month_against_the_same_days(client, database, before, expected):
    add(database, "2031-02-10", before)
    add(database, "2031-02-11", -77700)
    # The last transaction is from day 10, and today is day 20.
    add(database, "2031-03-10", -5000)
    assert expected in home(client)


def test_a_month_in_the_past_is_compared_complete(client, database):
    add(database, "2031-01-31", -1000)
    add(database, "2031-02-01", -3000)
    page = home(client, "2031-02")
    assert "20,00 € más que en enero" in page
    # There is nothing before January.
    assert " que en " not in home(client, "2031-01")


def test_the_last_day_of_a_short_month_compares_the_complete_month(client, database, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2031, 2, 28))
    add(database, "2031-01-31", -1000)
    add(database, "2031-02-28", -3000)
    assert "20,00 € más que en enero" in home(client)


def test_a_short_month_is_compared_until_its_end(client, database, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2031, 3, 30))
    add(database, "2031-02-28", -1000)
    add(database, "2031-03-30", -1000)
    assert "Lo mismo que en febrero" in home(client)


def test_the_day_that_ends_the_month_before_compares_it_complete(client, database, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: date(2031, 3, 28))
    add(database, "2031-02-28", -1000)
    add(database, "2031-03-28", -1000)
    assert "Lo mismo que en febrero" in home(client)


def test_a_future_date_does_not_make_the_comparison_longer(client, database):
    add(database, "2031-02-20", -1000)
    add(database, "2031-02-21", -1000)
    add(database, "2031-03-25", -1000)
    assert "Lo mismo que del 1 al 20 de febrero" in home(client)


def test_the_current_month_without_transactions(client, database):
    add(database, "2031-01-10", -1000)
    page = home(client)
    assert heading(page) == "Enero 2031"
    assert f'href="{INGRESS_PATH}/?month=2031-02" aria-label="Febrero 2031"' in page
    assert "?month=2030-12" not in page
    page = home(client, "2031-03")
    assert heading(page) == "Marzo 2031" and hero(page) == "0,00 €"
    assert "No hay gastos en este periodo." in page and " que del " not in page
    assert "?month=2031-04" not in page
    # What cannot be reached opens the default month.
    for month in ("2031-04", "2030-12", "2029", "x"):
        assert heading(home(client, month)) == "Enero 2031"


def test_several_months(client, database):
    add(database, "2030-06-01", -9900)
    add(database, "2031-01-10", -3000, "Mercadona")
    add(database, "2031-02-10", 500, "Abono de nómina")
    add(database, "2031-03-10", -1500, "Mercadona")
    page = home(client, "3m")
    assert heading(page) == "Últimos 3 meses" and hero(page) == "45,00 €"
    assert figure(page, "Media de gastos al mes") == "15,00 €"
    assert "<small>3 meses con movimientos</small>" in page
    assert bars(page) == [
        ("/?month=2031-03", "Marzo 2031", "15,00 €", "50"),
        ("/?month=2031-02", "Febrero 2031", "0,00 €", "0"),
        ("/?month=2031-01", "Enero 2031", "30,00 €", "100"),
        ("/transactions?month=3m&amp;category=1", "Supermercado", "45,00 €", "100"),
    ]
    assert "aria-label=" not in page[page.index('class="period"') : page.index("</h2>")]
    page = home(client, "2030")
    assert heading(page) == "Año 2030" and hero(page) == "99,00 €"
    assert chips(page)["2030"] == ("2030", True)
    assert "<small>1 mes con movimientos</small>" in page
    assert "Gastos por mes" not in page


def test_the_buttons_of_the_period(client, database):
    add(database, "2031-02-10", -1000)
    page = home(client, "2031-03")
    assert chips(page) == {
        "Este mes": ("2031-03", True),
        "3 meses": ("3m", False),
        "6 meses": ("6m", False),
        "12 meses": ("12m", False),
        "2031": ("2031", False),
    }
    assert [name for name, (_, chosen) in chips(home(client, "6m")).items() if chosen] == [
        "6 meses"
    ]


def test_choose_the_first_and_the_last_month(client, database):
    for day, cents in (("2030-11-10", -100), ("2030-12-10", -200), ("2031-02-10", -600)):
        add(database, day, cents)
    add(database, "2031-03-10", -5000)
    # The order of the two months does not matter.
    for first, last in (("2030-12", "2031-02"), ("2031-02", "2030-12")):
        response = client.get(f"/?from={first}&to={last}")
        assert response.status_code == 303
        assert response.headers["Location"] == f"{INGRESS_PATH}/?month=2030-12..2031-02"
    page = home(client, "2030-12..2031-02")
    assert heading(page) == "Diciembre 2030 a febrero 2031"
    assert hero(page) == "8,00 €" and figure(page, "Media de gastos al mes") == "4,00 €"
    assert [bar[1] for bar in bars(page)[:2]] == ["Febrero 2031", "Diciembre 2030"]
    first, last = re.findall(r'<option value="([^"]*)" selected>', page)
    assert (first, last) == ("2030-12", "2031-02")
    # The links go to the same months.
    assert "/transactions?month=2030-12..2031-02" in page
    page = text(client.get("/transactions?month=2030-12..2031-02"))
    assert "<dt>Movimientos</dt><dd>2</dd>" in page
    assert (
        '<option value="2030-12..2031-02" selected>Diciembre 2030 a febrero 2031</option>' in page
    )
    assert ".." not in text(client.get("/transactions?month=2031-02..2030-12"))
    # The same month twice is one month.
    assert client.get("/?from=2031-02&to=2031-02").headers["Location"].endswith("?month=2031-02")


def test_months_that_cannot_be_chosen(client, database):
    add(database, "2031-01-10", -100)
    add(database, "2031-03-10", -100)
    page = home(client)
    assert "<summary>Elegir meses</summary>" in page
    assert re.findall(r'<option value="([^"]*)" selected>', page) == ["2031-03", "2031-03"]
    for wrong in ("2030-12..2031-02", "2031-02..2031-04", "x..y"):
        assert heading(home(client, wrong)) == "Marzo 2031"
    # One of the two months is not enough.
    for query in ("from=2031-01", "to=2031-01"):
        assert heading(text(client.get(f"/?{query}"))) == "Marzo 2031"
    assert heading(home(client, "2031-01..2031-03")) == "Enero a marzo 2031"
    # A longer period shows the months that exist.
    page = home(client, "12m")
    assert re.findall(r'<option value="([^"]*)" selected>', page) == ["2031-01", "2031-03"]


def test_one_month_has_nothing_to_choose(client, database):
    add(database, "2031-03-10", -100)
    assert "Elegir meses" not in home(client)


def test_the_years_are_listed_the_newest_first(client, database):
    for day in ("2029-05-01", "2031-01-01", "2030-01-01"):
        add(database, day, -100)
    page = home(client)
    assert list(chips(page))[4:] == ["2031", "2030", "2029"]


def test_what_to_review(client, database):
    add(database, "2031-03-01", -5000, "Mercadona")
    assert "Por revisar" not in home(client)
    add(database, "2031-03-01", 5000, "Abono de nómina", account=2)
    assert "1 posible traspaso" in home(client)
    database.execute(
        "INSERT INTO import_drafts (account_id, filename, data) VALUES (1, 'a.csv', x'00')"
    )
    assert "1 archivo pendiente" in home(client)


def found(client, query):
    return names(text(client.get(f"/transactions?{query}")))


def test_the_search(client, database):
    add(database, "2031-03-04", -4530, "Farmacia Peña | REF-ÚNICA 77")
    add(database, "2031-03-03", 4530, "Otra tienda")
    add(database, "2031-02-02", -1234500, "Tercera 45 tienda")
    assert found(client, "q=PENA") == ["Farmacia Peña"]
    assert found(client, "q=ref+unica") == ["Farmacia Peña"]
    assert found(client, "q=45,30") == ["Farmacia Peña", "Otra Tienda"]
    assert found(client, "q=-45,30+€") == ["Farmacia Peña", "Otra Tienda"]
    assert found(client, "q=12.345,00") == ["Tercera 45 Tienda"]
    assert found(client, "q=45") == ["Tercera 45 Tienda"]
    assert found(client, "q=tienda&month=2031-03") == ["Otra Tienda"]
    assert found(client, "q=nada") == []
    # Signs alone search nothing.
    assert len(found(client, "q=+%25+")) == 3
    page = text(client.get("/transactions?q=<b>+tienda"))
    assert 'value="&lt;b&gt; tienda"' in page


def test_the_search_stays_in_the_links(client, database):
    add(database, "2031-03-04", -4530)
    page = text(client.get("/transactions?q=tienda+falsa&month=3m"))
    assert f'href="{INGRESS_PATH}/transactions/1?q=tienda+falsa&amp;month=3m"' in page
    assert f'href="{INGRESS_PATH}/transactions/export?q=tienda+falsa&amp;month=3m"' in page


def test_the_download(client, database):
    add(database, "2031-03-04", -123456, '=1+1 | Pago; "raro"')
    add(database, "2031-03-03", 5, "Mercadona", account=2)
    add(database, "2031-02-03", -700, "Ret. efectivo a debito")
    database.execute(
        "UPDATE transactions SET balance_cents = -5, value_on = '2031-03-05', "
        "product = '=2+2' WHERE id = 1"
    )
    response = client.get("/transactions/export?month=2031-03")
    assert response.headers["Content-Disposition"] == 'attachment; filename="movimientos.csv"'
    assert response.mimetype == "text/csv"
    rows = list(csv.reader(io.StringIO(response.data.decode("utf-8-sig")), delimiter=";"))
    assert rows == [
        [
            "Fecha",
            "Fecha valor",
            "Cuenta",
            "Comercio",
            "Tipo",
            "Categoría",
            "Importe",
            "Saldo",
            "Texto del banco",
            "Producto",
        ],
        [
            "04/03/2031",
            "05/03/2031",
            "Común",
            "'=1+1",
            "Normal",
            "",
            "-1234,56",
            "-0,05",
            '\'=1+1 | Pago; "raro"',
            "'=2+2",
        ],
        [
            "03/03/2031",
            "",
            "Ahorro",
            "Mercadona",
            "Normal",
            "Supermercado",
            "0,05",
            "",
            "Mercadona",
            "",
        ],
    ]
    everything = client.get("/transactions/export").data.decode()
    assert "Cajero;Efectivo;;-7,00" in everything


@pytest.mark.parametrize("start", ["=", "+", "-", "@", "\t", "\r"])
def test_a_formula_becomes_text(start):
    assert _csv_text(f"{start}1") == f"'{start}1"
    assert _csv_text(f"a{start}1") == f"a{start}1"


def test_csv_amounts():
    amounts = {None: "", 0: "0,00", 9: "0,09", -99: "-0,99", 100: "1,00", -123405: "-1234,05"}
    assert {cents: _csv_amount(cents) for cents in amounts} == amounts


def test_the_names_of_the_user_are_not_formulas(client, database):
    add(database, "2031-03-04", -100, "Mercadona")
    database.execute("UPDATE accounts SET name = '=A' WHERE id = 1")
    database.execute("UPDATE categories SET name = '=C' WHERE id = 1")
    row = client.get("/transactions/export").data.decode().splitlines()[1]
    assert row == "04/03/2031;;'=A;Mercadona;Normal;'=C;-1,00;;Mercadona;"


def test_a_choice_returns_to_the_search(client, database):
    add(database, "2031-03-04", -100)
    location = client.post("/transactions/1?q=falsa&month=3m", data={"target": "none"}).headers[
        "Location"
    ]
    assert location == f"{INGRESS_PATH}/transactions?q=falsa&month=3m"


def test_an_income_category_is_not_a_bar(client, database):
    add(database, "2031-03-04", -100)
    categorise.choose(database, 1, Target(category_id=14), whole_merchant=False)
    page = home(client)
    assert bars(page) == [] and figure(page, "Ingresos") == "-1,00 €"
