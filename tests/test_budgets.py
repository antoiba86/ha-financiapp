import re
from datetime import date

import pytest
from test_home import TODAY, add, figure, home
from test_import import text

from app import categorise, dates, db
from app.budgets import Budget, add_budgets, average_spending, list_budgets, save_budgets
from app.categorise import Target
from app.periods import MonthRule
from app.settings import save_month_start
from conftest import INGRESS_PATH

GROCERIES, RESTAURANTS, HOUSING, INCOME = 1, 2, 3, 14


@pytest.fixture
def database(client, tmp_path, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: TODAY)
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A')")
    yield connection
    connection.close()


def save(client, **budgets):
    """Send the form with the names "b1" for category 1."""
    data = {f"budget-{name[1:]}": value for name, value in budgets.items()}
    return client.post("/budgets", data=data)


def stored(connection):
    return dict(
        connection.execute(
            "SELECT id, monthly_budget_cents FROM categories WHERE monthly_budget_cents NOT NULL"
        ).fetchall()
    )


def card(page):
    """Return the budgets of the home page, or None."""
    found = re.search(r"<h2>Presupuestos</h2>(.*?)</section>", page)
    return found and found[1]


def rows(page):
    """Return the link, the name, the spending, the width, the colour and the text of each bar."""
    found = re.findall(
        rf'<li><a href="{INGRESS_PATH}([^"]*)"> <span class="bar-text"><span>(.*?)</span>'
        r'<span class="amount">(.*?)</span></span> <svg.*?<rect width="(\d+)%" height="100%" '
        r'rx="4"( class="over")?/></svg> <small>(.*?)</small>',
        card(page),
    )
    return [(*row[:4], bool(row[4]), re.sub("<.*?>", "", row[5])) for row in found]


def test_budget_figures():
    half = Budget("1", "A", 20000, 10000)
    assert (half.left_cents, half.used) == (10000, 50)
    assert Budget("1", "A", 20000, 19999).used == 99
    assert Budget("1", "A", 20000, 20000).used == 100
    over = Budget("1", "A", 20000, 30000)
    assert (over.left_cents, over.used) == (-10000, 150)
    refund = Budget("1", "A", 20000, -500)
    assert (refund.left_cents, refund.used) == (20500, 0)


def test_the_total_of_the_budgets():
    first, second = Budget("1", "A", 20000, 10000), Budget("2", "B", 5000, 7000)
    assert add_budgets([]) is None
    assert add_budgets([first]) == Budget("", "Total", 20000, 10000)
    assert add_budgets([first, second]) == Budget("", "Total", 25000, 17000)


def test_the_most_used_budget_is_first(database):
    save_budgets(database, {GROCERIES: 1000, RESTAURANTS: 1000, HOUSING: 1000, INCOME: 1000})
    assert list_budgets(database, {"3": 500, "2": 900, "4": 10, "14": 5}) == [
        Budget("2", "Restaurantes", 1000, 900),
        Budget("3", "Vivienda", 1000, 500),
        Budget("1", "Supermercado", 1000, 0),
    ]
    # Equal budgets are in the order of their names.
    assert [budget.key for budget in list_budgets(database, {})] == ["2", "1", "3"]


def test_the_database_refuses_a_budget_of_zero(database):
    with pytest.raises(db.sqlite3.IntegrityError):
        save_budgets(database, {GROCERIES: 500, RESTAURANTS: 0})
    assert stored(database) == {}


def test_save_and_remove_budgets(client, database):
    response = save(client, b1="1.234,50", b2=" 300 ", b3="45.5")
    assert (response.status_code, response.headers["Location"]) == (303, INGRESS_PATH + "/")
    assert stored(database) == {GROCERIES: 123450, RESTAURANTS: 30000, HOUSING: 4550}
    page = text(client.get("/budgets"))
    assert 'name="budget-1" value="1.234,50"' in page
    assert 'name="budget-4" value=""' in page
    assert "<dt>Total guardado</dt><dd><strong>1.580,00 €</strong></dd>" in page
    # An empty field removes the budget. A field that is not in the form changes nothing.
    save(client, b1="", b2="  ")
    assert stored(database) == {HOUSING: 4550}
    save(client, b3="")
    assert "Total guardado" not in text(client.get("/budgets"))


def test_only_expenses_have_a_budget(client, database):
    assert 'name="budget-14"' not in text(client.get("/budgets"))
    save(client, b14="100", b999="100")
    assert stored(database) == {}


@pytest.mark.parametrize("bad", ["0", "-5", "abc", "1,234", "10.000.000,01", "<b>"])
def test_a_wrong_budget_saves_nothing(client, database, bad):
    save(client, b1="100")
    response = save(client, b1="200", b2=bad)
    page = text(response)
    assert response.status_code == 422
    assert "mayor que cero, por ejemplo 1.234,56: Restaurantes.</p>" in page
    assert page.count('aria-invalid="true"') == 1
    # The user keeps what they typed.
    assert 'name="budget-1" value="200"' in page
    assert f'name="budget-2" value="{bad.replace("<", "&lt;").replace(">", "&gt;")}"' in page
    assert stored(database) == {GROCERIES: 10000}


def test_the_largest_budget(client, database):
    assert save(client, b1="10.000.000").status_code == 303
    assert stored(database) == {GROCERIES: 10**9}


def test_two_wrong_budgets_are_both_named(client, database):
    assert "1.234,56: Restaurantes, Supermercado.</p>" in text(save(client, b1="x", b2="0"))


def test_home_shows_what_is_left(client, database):
    add(database, "2031-03-02", -5000, "Mercadona")
    add(database, "2031-03-03", 1000, "Mercadona")
    add(database, "2031-03-04", -9900, "Restaurante falso")
    add(database, "2031-03-05", -7000, "Ret. efectivo a debito")
    add(database, "2031-02-05", -2500, "Mercadona")
    page = home(client)
    assert card(page) is None and "Poner presupuestos</small>" in page and "Sin definir" in page
    categorise.choose(database, 3, Target(categorise.NORMAL, RESTAURANTS), False)
    save(client, b1="50", b2="90", b3="700")
    page = home(client)
    link = "/transactions?month=2031-03&amp;category="
    assert rows(page) == [
        (f"{link}2", "Restaurantes", "99,00 €", "100", True,
         "⚠ 9,00 € más que el presupuesto de 90,00 €"),
        (f"{link}1", "Supermercado", "40,00 €", "80", False, "Quedan 10,00 € de 50,00 €"),
        (f"{link}3", "Vivienda", "0,00 €", "0", False, "Quedan 700,00 € de 700,00 €"),
    ]  # fmt: skip
    assert figure(page, "Presupuesto libre") == "701,00 €"
    assert "<small>139,00 € de 840,00 €</small>" in page
    assert '<rect width="16%" height="100%" rx="3"/>' in page
    assert '<small class="warning">⚠ 1 categoría por encima</small>' in page
    assert "Quedan 12 días de este mes, con hoy" in page
    assert "Cambiar los presupuestos</a>" in page and "Poner presupuestos" not in page
    # An earlier month uses its own spending, and has no days left.
    page = home(client, "2031-02")
    assert rows(page)[0][1:3] == ("Supermercado", "25,00 €")
    assert "de este mes, con hoy" not in page
    # A budget is for one month.
    assert card(home(client, "3m")) is None


def test_a_budget_that_is_spent(client, database):
    add(database, "2031-03-02", -5000, "Mercadona")
    save(client, b1="50")
    page = home(client)
    assert rows(page)[0][3:] == ("100", False, "Quedan 0,00 € de 50,00 €")
    assert figure(page, "Presupuesto libre") == "0,00 €" and "por encima" not in page
    save(client, b1="40", b2="1")
    page = home(client)
    assert figure(page, "Presupuesto libre") == "-9,00 €"
    assert '<rect width="100%" height="100%" rx="3" class="over"/>' in page


def test_the_last_day_of_the_month(client, database, monkeypatch):
    add(database, "2031-03-02", -5000, "Mercadona")
    save(client, b1="50")
    monkeypatch.setattr(dates, "today", lambda: date(2031, 3, 31))
    assert "Queda 1 día de este mes, con hoy" in home(client)
    # With another start of the month, the days end later.
    save_month_start(database, 2)
    assert "Quedan 2 días de este mes, con hoy" in home(client)


def test_the_average_uses_complete_months(client, database):
    assert average_spending(database, MonthRule(), "2031-03") is None
    add(database, "2031-03-02", -99900, "Mercadona")
    assert average_spending(database, MonthRule(), "2031-03") is None
    assert "Tu media" not in text(client.get("/budgets"))
    add(database, "2031-02-28", -1000, "Mercadona")
    page = text(client.get("/budgets"))
    assert "Tu media es de febrero 2031.</p>" in page
    assert "<small>Tu media: 10,00 €</small>" in page
    # A month without transactions does not count, and only the last 3 months are used.
    add(database, "2030-12-01", -2000, "Mercadona")
    add(database, "2030-11-01", -3001, "Mercadona")
    add(database, "2030-10-31", -50000, "Mercadona")
    averages = average_spending(database, MonthRule(), "2031-03")
    assert averages.cents == {"1": 2000}
    assert (averages.first_month, averages.last_month) == ("2030-11", "2031-02")
    page = text(client.get("/budgets"))
    assert "Tu media es de noviembre 2030 a febrero 2031.</p>" in page
    assert page.count("<small>Tu media:") == 1


def test_an_average_needs_spending(database):
    add(database, "2031-02-01", 2000, "Mercadona")
    add(database, "2031-02-01", -1, "Repsol")
    assert average_spending(database, MonthRule(), "2031-03").cents == {"5": 1}
    add(database, "2031-02-01", -2000, "Mercadona")
    assert average_spending(database, MonthRule(), "2031-03").cents == {"5": 1}
