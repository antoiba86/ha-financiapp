import re
from datetime import date, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_home import add, figure, heading, hero, home
from test_import import text

from app import dates, db
from app.balances import Balance, make_chart, month_ends, read_balance
from app.periods import MonthRule
from conftest import INGRESS_PATH

NOTHING_CHOSEN = "Elige una categoría o escribe un nombre."

TODAY = date(2031, 3, 20)


@pytest.fixture
def database(client, tmp_path, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: TODAY)
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A'), ('Ahorro', 'B')")
    yield connection
    connection.close()


def store(connection, *rows, account=1):
    """Each row is the day, the amount and the balance of the bank."""
    for day, cents, balance in rows:
        add(connection, day, cents, account=account)
        connection.execute(
            "UPDATE transactions SET balance_cents = ? WHERE id = last_insert_rowid()", (balance,)
        )


def days(connection, account=1):
    balance = read_balance(connection, account)
    return balance and [(day.isoformat(), cents) for day, cents in balance.days]


# --- balances ---


def test_the_balance_of_the_bank_in_any_order(database):
    # The bank lists the newest first, and other banks the oldest first.
    store(database, ("2031-03-02", -30, 60), ("2031-03-02", -10, 90), ("2031-03-01", 5, 100))
    store(database, ("2031-03-02", -10, 90), ("2031-03-02", -30, 60), account=2)
    assert days(database) == [("2031-03-01", 100), ("2031-03-02", 60)]
    assert days(database, 2) == [("2031-03-02", 60)]
    assert read_balance(database, 1).from_bank


def test_a_day_without_a_clear_end_uses_the_amounts(database):
    # The charge and its refund make a circle, so the balances do not say which one was last.
    store(database, ("2031-03-01", 5, 100), ("2031-03-02", -10, 90), ("2031-03-02", 10, 100))
    # A row is missing between these two.
    store(database, ("2031-03-03", -1, 99), ("2031-03-03", -2, 50))
    store(database, ("2031-03-04", -7, None))
    assert days(database) == [
        ("2031-03-01", 100),
        ("2031-03-02", 100),
        ("2031-03-03", 97),
        ("2031-03-04", 90),
    ]


def test_a_later_balance_of_the_bank_corrects_a_gap(database):
    store(database, ("2031-01-01", 5, 100), ("2031-03-01", -1, 500))
    assert days(database) == [("2031-01-01", 100), ("2031-03-01", 500)]


def test_the_days_before_the_first_balance_are_calculated(database):
    store(database, ("2031-01-01", 50, None), ("2031-01-02", 20, None), ("2031-01-03", -5, 100))
    assert days(database) == [("2031-01-01", 85), ("2031-01-02", 105), ("2031-01-03", 100)]


def test_no_balance(database):
    assert read_balance(database, 1) is None
    store(database, ("2031-01-01", -50, None))
    assert read_balance(database, 1) is None


@given(st.lists(st.tuples(st.integers(0, 5), st.integers(-9, 9).filter(bool)), min_size=1))
def test_the_chain_gives_the_real_balance_of_each_day(tmp_path_factory, movements):
    """Whatever the amounts, the result is the balance that the bank had."""
    path = tmp_path_factory.mktemp("chain") / "finance.db"
    db.migrate(path)
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('A', 'A')")
    movements = [(-1, 1000), *sorted(movements, key=lambda item: item[0])]
    balance, expected, rows = 0, {}, []
    for number, cents in movements:
        balance += cents
        day = (date(2031, 1, 10) + timedelta(days=number)).isoformat()
        expected[day] = balance
        rows.append((1, day, cents, balance, "x"))
    connection.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, balance_cents, "
        "raw_description) VALUES (?, ?, ?, ?, ?)",
        reversed(rows),
    )
    assert days(connection) == list(expected.items())
    connection.close()


# --- the sum of the transactions ---


def test_the_transactions_give_the_balance(client, database):
    store(database, ("2031-03-15", -4000, None), ("2031-03-01", 10000, None))
    store(database, ("2031-03-15", -6000, None))
    assert days(database) == [("2031-03-01", 10000), ("2031-03-15", 0)]
    page = text(client.get("/accounts/1"))
    assert "<small>Saldo a 15/03/2031</small>0,00 €" in page
    assert "Es la suma de tus movimientos desde el 01/03/2031, empezando en 0,00 €." in page
    assert "<summary>Corregir el saldo</summary>" in page and "no trae el saldo" not in page
    assert "hasta el 15/03/2031 · saldo calculado</small>" in home(client)
    # The balance that the user writes wins.
    write(client, "5,00", on="2031-03-15")
    assert days(database) == [("2031-03-01", 10500), ("2031-03-15", 500)]
    assert "Es la suma" not in text(client.get("/accounts/1"))
    assert "saldo calculado" not in home(client)


def test_a_missing_extract_gives_no_sum(client, database):
    # The end is above zero, but the account cannot be below zero on the second day.
    store(
        database, ("2031-03-01", 100, None), ("2031-03-02", -101, None), ("2031-03-03", 900, None)
    )
    assert days(database) is None
    page = text(client.get("/accounts/1"))
    assert "Tus movimientos suman menos de 0,00 € algún día" in page
    # The extract that was missing gives the balance.
    store(database, ("2031-02-01", 1, None))
    assert days(database)[-1] == ("2031-03-03", 900)
    assert "suman menos" not in text(client.get("/accounts/1"))


def test_an_empty_account_has_no_sum(client, database):
    page = text(client.get("/accounts/1"))
    assert "no trae el saldo" in page and "suman menos" not in page


# --- the balance that the user writes ---


def write(client, balance, on="2031-03-10", account=1):
    return client.post(f"/accounts/{account}/balance", data={"balance": balance, "on": on})


def test_a_written_balance_gives_the_others(client, database):
    store(database, ("2031-03-01", -100, None), ("2031-03-15", -50, None))
    page = text(client.get("/accounts/1"))
    assert "El extracto de A no trae el saldo." in page and "<h2>Añadir el saldo</h2>" in page
    assert 'name="on" value="2031-03-20" max="2031-03-20"' in page
    assert "Común <strong>Añadir saldo</strong>" in home(client)
    response = write(client, "1.000,00")
    assert response.status_code == 303
    assert response.headers["Location"] == f"{INGRESS_PATH}/accounts/1"
    assert days(database) == [("2031-03-01", 100000), ("2031-03-10", 100000), ("2031-03-15", 99950)]
    page = text(client.get("/accounts/1"))
    assert "<small>Saldo a 15/03/2031</small>999,50 €" in page
    assert "<summary>Corregir el saldo</summary>" in page
    # A day with transactions: the balance is the one at its end.
    write(client, "-20", on="2031-03-15")
    assert days(database) == [("2031-03-01", -1950), ("2031-03-15", -2000)]


def test_the_balance_of_the_bank_wins(client, database):
    write(client, "7,00")
    store(database, ("2031-03-01", -100, 5000))
    assert days(database) == [("2031-03-01", 5000)]
    page = text(client.get("/accounts/1"))
    assert "Corregir el saldo" not in page and "Añadir el saldo" not in page


@pytest.mark.parametrize(
    ("written", "cents"),
    [("1.234,56", 123456), ("1234.56", 123456), ("1.234", 123400), ("-5 €", -500), ("0", 0)],
)
def test_how_a_balance_can_be_written(client, database, written, cents):
    assert write(client, written).status_code == 303
    assert days(database) == [("2031-03-10", cents)]


@pytest.mark.parametrize(
    ("balance", "on", "message"),
    [
        ("", "2031-03-10", "Escribe el saldo, por ejemplo 1.234,56."),
        ("mucho", "2031-03-10", "Escribe el saldo, por ejemplo 1.234,56."),
        ("1,234", "2031-03-10", "Escribe el saldo, por ejemplo 1.234,56."),
        ("10000000000,01", "2031-03-10", "El saldo es demasiado grande."),
        ("5,00", "", "Elige el día del saldo."),
        ("5,00", "2031-03-21", "Elige un día que no sea futuro."),
        ("5,00", "1999-12-31", "Elige un día que no sea futuro."),
    ],
)
def test_a_wrong_balance_is_explained(client, database, balance, on, message):
    response = write(client, balance, on)
    page = text(response)
    assert response.status_code == 422 and f'role="alert">{message}</p>' in page
    assert f'name="balance" value="{balance}"' in page
    assert days(database) is None


def test_the_limits_of_a_balance(client, database):
    assert write(client, "10000000000,00", "2031-03-20").status_code == 303
    assert write(client, "5,00", "2000-01-01").status_code == 303


def test_a_wrong_account_keeps_what_the_user_wrote(client, database):
    assert 'name="name" value=""' in text(client.get("/accounts"))
    page = text(client.post("/accounts", data={"name": "común", "bank": "Banco falso"}))
    assert "Ya tienes una cuenta con ese nombre." in page
    assert 'name="name" value="común"' in page and 'name="bank" value="Banco falso"' in page


def test_an_account_that_does_not_exist(client, database):
    assert client.get("/accounts/9").status_code == 404
    assert write(client, "5,00", account=9).status_code == 404
    assert write(client, "", account=9).status_code == 404


def test_the_total_names_the_missing_balances(client, database):
    page = home(client)
    assert "Saldo total" not in page and "Saldo sin contar" not in page and "Falta el" not in page
    store(database, ("2031-03-01", -100, 5000))
    page = home(client)
    assert '<p class="hero"><small>Saldo sin contar todas las cuentas</small>50,00 €</p>' in page
    assert "⚠ Falta el saldo de Ahorro</p>" in page
    assert f'<a href="{INGRESS_PATH}/accounts/2">' in page
    assert "Común <strong>50,00 €</strong>" in page
    write(client, "7,50", account=2)
    page = home(client)
    assert '<p class="hero"><small>Saldo total</small>57,50 €</p>' in page
    assert "Falta el saldo" not in page
    database.execute("DELETE FROM accounts WHERE id = 2")
    assert "<small>Saldo total</small>50,00 €" in home(client)


# --- the chart ---


def test_the_chart_draws_steps():
    start = date(2031, 1, 1)
    changes = [(0, 100), (1, 300), (3, 300), (4, 200)]
    chart = make_chart(Balance([(start + timedelta(days=n), cents) for n, cents in changes], True))
    assert chart.path == "M0 160H150V0H600V80"
    assert (chart.highest, chart.lowest) == (300, 100)
    assert chart.points == [
        (start + timedelta(days=n), cents) for n, cents in enumerate([100, 300, 300, 300, 200])
    ]


def test_the_chart_shows_the_last_days_only():
    changes = [(date(2030, 1, 1), 5), (date(2031, 1, 1), 7), (date(2031, 1, 9), 7)]
    chart = make_chart(Balance(changes, True), days=10)
    assert chart.points[0] == (date(2030, 12, 30), 5) and len(chart.points) == 11
    # A balance that never changes is a line in the middle.
    assert make_chart(Balance(changes, True), days=5).path == "M0 80H600V80"
    assert make_chart(Balance(changes[:1], True)) is None


def test_the_end_of_each_month(client, database):
    balance = Balance(
        [(date(2030, 12, 31), 1), (date(2031, 2, 26), 2), (date(2031, 2, 27), 3)], True
    )
    assert month_ends(balance, MonthRule()) == [("2031-02", 3), ("2031-01", 1), ("2030-12", 1)]
    assert month_ends(balance, MonthRule(27))[:2] == [("2031-03", 3), ("2031-02", 2)]
    old = Balance([(date(2020, 1, 1), 1), (date(2031, 2, 1), 2)], True)
    assert len(month_ends(old, MonthRule())) == 12
    store(database, ("2031-02-01", 5, 100), ("2031-03-01", 5, 105))
    page = text(client.get("/accounts/1"))
    assert "<dt>Marzo 2031</dt><dd>1,05 €</dd><dt>Febrero 2031</dt><dd>1,00 €</dd>" in page
    assert 'viewBox="0 0 600 160"' in page
    assert 'data-points=\'[["01/02/2031", "1,00\\u00a0\\u20ac"], ' in page


# --- months that start on payday ---


def test_the_days_of_a_month():
    late, early = MonthRule(27), MonthRule(5)
    assert late.dates("2031-02", TODAY) == ("2031-01-27", "2031-02-26")
    assert early.dates("2031-02", TODAY) == ("2031-02-05", "2031-03-04")
    assert MonthRule(15).dates("2031-02", TODAY)[0] == "2031-02-15"
    assert MonthRule(16).dates("2031-02", TODAY)[0] == "2031-01-16"
    assert late.dates("2031", TODAY) == ("2030-12-27", "2031-12-26")
    assert MonthRule(20).dates("3m", TODAY) == ("2031-01-20", "2031-04-19")


@given(st.integers(1, 28), st.dates(date(2000, 1, 1), date(2099, 1, 1)))
def test_every_day_is_in_its_month_and_sql_agrees(start_day, day):
    rule = MonthRule(start_day)
    month = rule.month_of(day)
    assert rule.first_day(month) <= day <= rule.last_day(month)
    connection = db.connect(":memory:")
    query = f"SELECT {rule.sql} FROM (SELECT ? AS booked_on)"  # noqa: S608 (constants only)
    assert connection.execute(query, (day.isoformat(),)).fetchone()[0] == month
    connection.close()


def test_the_month_start_changes_every_page(client, database):
    add(database, "2031-02-26", -100)
    add(database, "2031-02-27", -2000)
    add(database, "2031-03-02", -500)
    assert "Del 27/" not in home(client)
    assert client.post("/settings", data={"month_start": "27"}).status_code == 303
    page = text(client.get("/settings"))
    assert re.findall(r'<option value="(\d+)"', page) == [str(day) for day in range(1, 29)]
    assert '<option value="27" selected>El día 27</option>' in page
    assert "Ahora, marzo 2031 va del 27/02/2031 al 26/03/2031." in page
    page = home(client)
    assert (heading(page), hero(page)) == ("Marzo 2031", "25,00 €")
    assert "Del 27/02/2031 al 26/03/2031" in page
    # The last transaction is on the fourth day of the month.
    assert "25,00 € más que" not in page
    assert hero(home(client, "2031-02")) == "1,00 €"
    page = text(client.get("/transactions?month=2031-03"))
    assert re.findall(r'<td class="date">(.*?)</td>', page) == ["02/03/2031", "27/02/2031"]
    page = home(client, "3m")
    assert figure(page, "Media de gastos al mes") == "13,00 €"
    client.post("/settings", data={"month_start": "1"})
    assert hero(home(client)) == "5,00 €"


def test_the_comparison_from_payday(client, database, monkeypatch):
    client.post("/settings", data={"month_start": "27"})
    add(database, "2031-01-27", -1000)
    add(database, "2031-02-01", -1000)
    add(database, "2031-02-02", -9000)
    add(database, "2031-03-04", -5000)
    # Day 6 of the month is 4 March now, and 1 February before.
    assert "30,00 € más que del 27 de enero al 1 de febrero" in home(client)
    monkeypatch.setattr(dates, "today", lambda: date(2031, 3, 27))
    assert "60,00 € menos que en febrero" in home(client, "2031-03")


@pytest.mark.parametrize("day", ["0", "29", "x", ""])
def test_a_wrong_month_start(client, database, day):
    response = client.post("/settings", data={"month_start": day})
    assert response.status_code == 422 and "Elige un día de la lista." in text(response)
    assert '<option value="1" selected>El día 1 (mes natural)</option>' in text(response)


# --- change several transactions ---


def kinds(connection):
    rows = connection.execute(
        "SELECT type, category_id, category_source FROM transactions ORDER BY id"
    )
    return [tuple(row) for row in rows]


def test_change_several(client, database):
    for cents in (-100, -200, -300):
        add(database, "2031-03-01", cents)
    page = text(client.get("/transactions?month=2031-03&category=none"))
    link = "/transactions/edit?month=2031-03&amp;category=none"
    assert f'href="{INGRESS_PATH}{link}">Cambiar varios</a>' in page
    page = text(client.get("/transactions/edit?month=2031-03&category=none"))
    assert re.findall(r'name="id" value="(\d+)"', page) == ["1", "2", "3"]
    assert f'action="{INGRESS_PATH}{link}"' in page
    response = client.post(
        "/transactions/edit?month=2031-03&category=none",
        data={"id": ["1", "3", "3", "99", "x"], "target": "10"},
    )
    assert response.status_code == 303
    assert response.headers["Location"] == (
        f"{INGRESS_PATH}/transactions?changed=2&month=2031-03&category=none"
    )
    assert kinds(database) == [
        ("normal", 10, "user"),
        ("normal", None, None),
        ("normal", 10, "user"),
    ]
    assert database.execute("SELECT count(*) FROM rules").fetchone()[0] == 0
    page = text(client.get("/transactions?changed=2"))
    assert 'role="status">2 movimientos cambiados</p>' in page
    client.post("/transactions/edit", data={"id": "1", "target": "transfer"})
    assert kinds(database)[0] == ("transfer", None, "user")
    client.post("/transactions/edit", data={"id": "1", "target": "none"})
    assert kinds(database)[0] == ("normal", None, "user")
    for query in ("", "?changed=0", "?changed=x"):
        assert 'role="status"' not in text(client.get(f"/transactions{query}"))


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"target": "10"}, "Marca al menos un movimiento."),
        ({"id": "x", "target": "10"}, "Marca al menos un movimiento."),
        ({"id": "2", "target": ""}, NOTHING_CHOSEN),
        ({"id": "2", "target": "", "name": "..."}, "Escribe un nombre con letras o números."),
        (
            {"id": "2", "target": "10", "name": "x" * 101},
            "Usa como máximo 100 caracteres en el nombre.",
        ),
        ({"id": "2", "target": "99"}, "Elige una categoría."),
    ],
)
def test_a_wrong_change_changes_nothing(client, database, form, message):
    add(database, "2031-03-01", -100)
    add(database, "2031-03-01", -200)
    response = client.post("/transactions/edit", data=form)
    page = text(response)
    assert response.status_code == 422 and f'role="alert">{message}</p>' in page
    assert re.findall(r'value="(\d+)" checked', page) == (["2"] if form.get("id") == "2" else [])
    assert ('<option value="10" selected>' in page) == (form["target"] == "10")
    assert kinds(database) == [("normal", None, None)] * 2


def test_change_several_on_the_second_page(client, database, monkeypatch):
    monkeypatch.setattr("app.transactions.PAGE_SIZE", 2)
    monkeypatch.setattr("app.category_routes.PAGE_SIZE", 2)
    for cents in (-100, -200, -300):
        add(database, "2031-03-01", cents)
    page = text(client.get("/transactions?page=2"))
    assert f'href="{INGRESS_PATH}/transactions/edit?page=2">Cambiar varios</a>' in page
    page = text(client.get("/transactions/edit?page=2"))
    assert re.findall(r'name="id" value="(\d+)"', page) == ["3"]
    assert "Son los de la página 2 de 2." in page


def test_change_several_names_the_account_when_the_list_has_more_than_one(client, database):
    add(database, "2031-03-02", -500)
    assert "<small>Común</small>" in text(client.get("/transactions/edit"))
    assert "<small>Común</small>" not in text(client.get("/transactions/edit?account=1"))
    database.execute("DELETE FROM accounts WHERE id = 2")
    assert "<small>Común</small>" not in text(client.get("/transactions/edit"))
