"""Charges that repeat. The example day is 20 March 2031."""

import re
from datetime import date

import pytest
from test_home import TODAY, add, database, home
from test_import import text
from test_transactions import names

from app import categorise, dates
from app.categorise import Target
from app.main import create_app
from app.recurring import (
    Payment,
    Recurring,
    add_months,
    find_recurring,
    list_rises,
    list_upcoming,
    recurring_ids,
    round_division,
)
from conftest import INGRESS_PATH

__all__ = ["database"]  # fixture

MONTHLY = ("2030-12-05", "2031-01-07", "2031-02-05", "2031-03-05")
BILL = "Adeudo Luz Falsa"


def add_all(connection, days, cents, description="Series Falsas", account=1):
    amounts = cents if isinstance(cents, list) else [cents] * len(days)
    for day, amount in zip(days, amounts, strict=True):
        add(connection, day, -amount, description, account)


def found(connection, today=TODAY):
    return [
        (item.merchant, item.months, len(item.payments), item.ended)
        for item in find_recurring(connection, today)
    ]


def only(connection, today=TODAY):
    (charge,) = find_recurring(connection, today)
    return charge


@pytest.mark.parametrize(
    ("day", "months", "expected"),
    [
        (date(2031, 1, 31), 1, date(2031, 2, 28)),
        (date(2031, 12, 5), 1, date(2032, 1, 5)),
        (date(2031, 11, 30), 3, date(2032, 2, 29)),
        (date(2031, 3, 5), 12, date(2032, 3, 5)),
        (date(2031, 6, 5), 6, date(2031, 12, 5)),
    ],
)
def test_add_months(day, months, expected):
    assert add_months(day, months) == expected


def test_round_division():
    assert [round_division(number, 4) for number in (0, 1, 2, 4, 5, 6)] == [0, 0, 1, 1, 1, 2]


def test_a_subscription(database):
    add_all(database, MONTHLY, 999)
    charge = only(database)
    assert (charge.merchant, charge.months, charge.ended) == ("Series Falsas", 1, False)
    assert charge.payments[0] == Payment(date(2030, 12, 5), 999, (1,))
    assert (charge.last.day, charge.next_on) == (date(2031, 3, 5), date(2031, 4, 5))
    assert (charge.cents, charge.yearly_cents, charge.change, charge.varies) == (
        999,
        11988,
        None,
        False,
    )
    assert charge.ids == {1, 2, 3, 4}


@pytest.mark.parametrize(
    ("days", "months"),
    [
        (("2031-01-05", "2031-02-05", "2031-03-05"), 1),
        # 6 days of difference are possible, 7 are not.
        (("2031-01-05", "2031-02-11", "2031-03-05"), 1),
        (("2031-01-05", "2031-02-12", "2031-03-05"), None),
        (("2030-11-05", "2031-01-05", "2031-03-05"), 2),
        (("2030-09-05", "2030-12-05", "2031-03-05"), 3),
        (("2030-03-05", "2030-09-05", "2031-03-05"), 6),
        (("2029-03-05", "2030-03-05", "2031-03-05"), 12),
        (("2031-02-05", "2031-03-05"), None),
        (("2030-03-05", "2031-03-05"), None),
        (("2031-02-19", "2031-02-26", "2031-03-05"), None),
        (("2030-11-05", "2031-03-05", "2031-03-12"), None),
    ],
)
def test_the_frequencies(database, days, months):
    add_all(database, days, 999)
    expected = [] if months is None else [("Series Falsas", months, len(days), False)]
    assert found(database) == expected


@pytest.mark.parametrize(
    ("days", "months"),
    [(("2030-03-05", "2031-03-05"), 12), (("2030-09-05", "2031-03-05"), 6),
     (("2030-12-05", "2031-03-05"), None)],
)  # fmt: skip
def test_a_yearly_bill_needs_two_charges(database, days, months):
    add_all(database, days, [30000, 42000], BILL)
    assert [item[1] for item in found(database)] == ([] if months is None else [months])


def test_the_category_also_says_that_it_is_a_bill(client, database):
    add_all(database, ("2030-03-05", "2031-03-05"), [30000, 42000], "Compañía Falsa")
    assert found(database) == []
    insurance = database.execute("SELECT id FROM categories WHERE key = 'insurance'").fetchone()[0]
    categorise.choose(database, 1, Target(category_id=insurance), whole_merchant=True)
    assert found(database) == [("Compañía Falsa", 12, 2, False)]


def test_only_a_bill_can_change_its_amount(database):
    days = ("2031-01-05", "2031-02-05", "2031-03-05")
    add_all(database, days, [4000, 9000, 6000], BILL)
    add_all(database, days, [4000, 9000, 6000], "Restaurante falso")
    add_all(database, days, [1000, 1250, 1000], "Peluquería falsa")
    add_all(database, days, [1000, 1251, 1251], "Librería falsa")
    assert [item[0] for item in found(database)] == ["Luz Falsa", "Peluquería Falsa"]
    bill = find_recurring(database, TODAY)[0]
    assert (bill.varies, bill.cents, bill.yearly_cents, bill.change) == (True, 6333, 75996, None)


@pytest.mark.parametrize(
    ("cents", "payments"),
    [
        ([999, 999, 999, 1998], 4),
        # More than double is another purchase, and so is a jump without a steady price before.
        ([999, 999, 999, 1999], None),
        ([800, 999, 999, 1998], 4),
        ([999, 800, 1100, 1100], None),
        ([800, 1050, 900, 800], 3),
    ],
)
def test_a_steady_price_can_jump(database, cents, payments):
    add_all(database, MONTHLY, cents)
    # Without the last charge, the first three can still be a series of the same amount.
    counts = [len(item.payments) for item in find_recurring(database, TODAY)]
    expected = [payments] if payments else ([3] if cents.count(cents[0]) == 3 else [])
    assert counts == expected


def test_the_third_charge_can_be_the_new_price(database):
    add_all(database, MONTHLY[1:], [999, 999, 1998])
    assert only(database).change == (999, date(2031, 3, 5))


def test_the_average_is_of_the_last_year(database):
    days = [add_months(date(2030, 2, 5), number).isoformat() for number in range(14)]
    add_all(database, days, [90000, 90000, *([4000, 5000] * 6)], BILL)
    assert only(database).cents == 4500


def test_the_charges_of_a_day_are_one(database):
    for day in ("2031-01-05", "2031-02-05", "2031-03-05"):
        add_all(database, (day, day), [1000, 700], "Teléfono falso")
    charge = only(database)
    assert (charge.cents, len(charge.payments), len(charge.ids)) == (1700, 3, 6)


def test_a_subscription_between_other_purchases(database):
    days = ("2031-01-05", "2031-02-05", "2031-03-05")
    add_all(database, days, 499, "Bazar falso")
    add_all(database, ("2031-01-09", "2031-01-20", "2031-03-11"), [2000, 350, 1200], "Bazar falso")
    charge = only(database)
    assert (charge.merchant, charge.cents, charge.ids) == ("Bazar Falso", 499, {1, 2, 3})


def test_an_older_pause_does_not_hide_a_charge(database):
    add_all(database, ("2030-05-05", "2030-06-05", *MONTHLY), 999)
    assert found(database) == [("Series Falsas", 1, 4, False)]


def test_what_is_not_a_charge_never_repeats(database):
    days = ("2031-01-05", "2031-02-05", "2031-03-05")
    for day in days:
        add(database, day, 150000, "Abono de nómina")
        add(database, day, -5000, "Ret. efectivo a debito")
        add(database, day, -7000, "Transferencia realizada")
        add(database, day, -3000, "Traspaso falso")
    categorise.choose(database, 4, Target("transfer"), whole_merchant=True)
    assert found(database) == []


def test_a_charge_that_stops(database):
    add_all(database, ("2030-11-05", "2030-12-05", "2031-01-05"), 999)
    # Without a newer extract, nobody knows.
    assert only(database).ended is False
    add(database, "2031-02-11", -100, "Otra tienda")
    assert only(database).ended is False
    # Another account says nothing about this one.
    add(database, "2031-03-10", -100, "Otra tienda", account=2)
    assert only(database).ended is False
    add(database, "2031-02-12", -100, "Otra tienda")
    assert only(database).ended is True
    assert only(database, date(2031, 2, 11)).ended is False


def series(cents, months=1):
    payments = tuple(
        Payment(add_months(date(2031, 1, 5), months * number), amount, (number,))
        for number, amount in enumerate(cents)
    )
    return Recurring("Falsa", months, payments, ended=False)


@pytest.mark.parametrize(
    ("charge", "change", "varies", "cents"),
    [
        (series([999, 999, 1299]), (999, date(2031, 3, 5)), False, 1299),
        (series([999, 999, 1299, 1299]), (999, date(2031, 3, 5)), False, 1299),
        (series([1299, 1299, 999]), (1299, date(2031, 3, 5)), False, 999),
        (series([999, 999, 999]), None, False, 999),
        (series([999, 1299, 1299]), None, True, 1199),
        (series([900, 999, 1299, 1299, 1299]), None, False, 1299),
        (series([4000, 5000, 4500]), None, True, 4500),
        (series([30000, 33000], months=12), (30000, date(2032, 1, 5)), False, 33000),
        (series([30000, 33000], months=6), (30000, date(2031, 7, 5)), False, 33000),
        (series([30000], months=12), None, False, 30000),
    ],
)
def test_the_change_of_a_price(charge, change, varies, cents):
    assert (charge.change, charge.varies, charge.cents) == (change, varies, cents)


def test_the_next_charges():
    monthly, yearly = series([999, 999, 999]), series([30000, 30000], months=12)
    gone = Recurring("Vieja", 1, monthly.payments, ended=True)
    today = date(2031, 4, 5)
    assert monthly.next_on == today
    upcoming = [
        (item.day, item.late, item.charge.months)
        for item in list_upcoming([gone, yearly, monthly], today)
    ]
    assert upcoming == [(date(2031, 4, 5), False, 1), (date(2031, 5, 5), False, 1)]
    # 60 days, and the first one is late.
    days = [(item.day, item.late) for item in list_upcoming([monthly], date(2031, 4, 6))]
    assert days == [
        (date(2031, 4, 5), True),
        (date(2031, 5, 5), False),
        (date(2031, 6, 5), False),
    ]
    # A second charge can be today.
    days = [(item.day, item.late) for item in list_upcoming([monthly], date(2031, 5, 5))]
    assert days[:2] == [(date(2031, 4, 5), True), (date(2031, 5, 5), False)]
    assert len(list_upcoming([yearly], date(2032, 11, 6))) == 1
    assert list_upcoming([yearly], date(2032, 11, 5)) == []


def test_a_late_charge_is_shown_once():
    days = [(item.day, item.late) for item in list_upcoming([series([9] * 3)], date(2031, 6, 1))]
    assert days[0] == (date(2031, 4, 5), True)
    assert [late for _day, late in days[1:]] == [False, False]
    assert days[1][0] == date(2031, 6, 5)


def test_a_rise_is_news_for_some_weeks():
    up, down = series([999, 999, 1299]), series([1299, 1299, 999])
    gone = Recurring("Vieja", 1, up.payments, ended=True)
    charges = [up, down, gone, series([5, 5, 5])]
    assert list_rises(charges, date(2031, 4, 19)) == [up]
    assert list_rises(charges, date(2031, 4, 20)) == []


def test_the_ids_of_no_charge():
    assert recurring_ids([]) == set()


def page(client):
    return text(client.get("/recurring"))


def test_an_empty_page(client, database):
    assert "Todavía no hay cargos recurrentes" in page(client)
    assert "Próximos 60 días" not in page(client)
    assert "Próximos cargos" not in home(client)


def test_the_page(client, database):
    add_all(database, MONTHLY, [999, 999, 999, 1299])
    add_all(database, ("2030-03-10", "2031-03-10"), 30000, "Adeudo Seguro Falso")
    add_all(database, ("2030-09-05", "2030-10-05", "2030-11-05"), 500, "Revista falsa")
    html = page(client)
    assert "<dt>Al mes, de media</dt><dd>37,99 €</dd>" in html
    assert "<dt>Al año</dt><dd>455,88 €</dd>" in html
    assert f'href="{INGRESS_PATH}/transactions?recurring=1"' in html
    assert "⚠ 1 cargo ha subido de precio: Series Falsas." in html
    assert "▲ Subió el 05/03/2031: antes 9,99 €" in html
    order = [html.index(part) for part in (
        "<h2>Próximos 60 días</h2>", "<strong>Series Falsas</strong><small>05/04/2031</small>",
        "<small>05/05/2031</small>", "<h2>Cada mes</h2>", "<h2>Cada año</h2>",
        "Próximo cargo: 10/03/2032", "Ya no llegan (1)", "Revista Falsa",
        "Último cargo el 05/11/2030",
    )]  # fmt: skip
    assert order == sorted(order)
    assert "Cada 2 meses" not in html
    assert "aún no aparece" not in html


def test_a_late_charge_and_a_lower_price(client, database):
    days = ("2030-12-16", "2031-01-16", "2031-02-16")
    add_all(database, days, [1299, 1299, 999])
    html = page(client)
    assert "16/03/2031 · aún no aparece" in html
    assert "▼ Bajó el 16/02/2031: antes 12,99 €" in html and "⚠" not in html
    assert "16/03/2031 · aún no aparece" in home(client, "2031-03")


def test_the_most_expensive_goes_first(client, database):
    add_all(database, MONTHLY, 500, "Barata falsa")
    add_all(database, MONTHLY, 900, "Cara falsa")
    monthly = page(client).split("<h2>Cada mes</h2>")[1]
    assert monthly.index("Cara Falsa") < monthly.index("Barata Falsa")


def test_the_home_page(client, database):
    for number in range(4):
        add_all(database, MONTHLY, [999, 999, 999, 1200 + number], f"Serie {'abcd'[number]} falsa")
    html = home(client)
    card = html.split("<h2>Próximos cargos</h2>")[1].split("</section>")[0]
    assert card.count("<li>") == 3 and "05/04/2031" in card and "-12,00 €" in card
    assert f'{INGRESS_PATH}/recurring"><span>4 cargos han subido de precio' in html
    # The next charges belong to now, and not to an earlier month.
    assert "Próximos cargos" not in home(client, "2031-02")


def test_the_filter_and_the_mark(client, database):
    add_all(database, MONTHLY, 999)
    add(database, "2031-03-06", -5000, "Mercadona")
    everything = text(client.get("/transactions"))
    assert everything.count("↻ Recurrente") == 4 and "Mercadona" in everything
    assert 'name="recurring" value="1"><span>Solo recurrentes' in everything
    html = text(client.get("/transactions?recurring=1"))
    assert names(html) == ["Series Falsas"] * 4
    assert html.count("↻ Recurrente") == 4 and 'value="1" checked>' in html
    assert "<dt>Gastos</dt><dd>39,96 €</dd>" in html
    # The filter stays in the links, and in the file.
    assert re.search(r'/transactions/4\?recurring=1"', html)
    assert "Mercadona" not in client.get("/transactions/export?recurring=1").get_data(as_text=True)
    empty = text(client.get("/transactions?recurring=1&q=mercadona"))
    assert "Has elegido: «mercadona» · Solo recurrentes." in empty
    assert names(text(client.get("/transactions?recurring=0")))[0] == "Mercadona"


def choose(client, transaction_id, repeats):
    return client.post(f"/transactions/{transaction_id}/repeats", data={"repeats": repeats})


def test_the_user_says_that_it_never_repeats(client, database):
    add_all(database, MONTHLY, 999)
    html = text(client.get("/transactions/1"))
    assert "Cada mes. Próximo cargo: 05/04/2031." in html
    response = choose(client, 1, "never")
    assert response.headers["Location"] == f"{INGRESS_PATH}/recurring"
    assert found(database) == []
    # A later charge follows the choice.
    add(database, "2031-03-18", -999, "Series Falsas")
    assert found(database) == []
    html = text(client.get("/transactions/1"))
    assert "No vemos que este cargo se repita." in html
    assert '<option value="never" selected>' in html
    choose(client, 1, "auto")
    assert database.execute("SELECT count(repeats) FROM transactions").fetchone()[0] == 0


def test_the_user_says_how_often_it_repeats(client, database):
    add(database, "2031-01-10", -30000, "Compañía Falsa")
    add(database, "2031-01-10", -5000, "Otra tienda")
    choose(client, 1, "12")
    charge = only(database)
    assert (charge.months, charge.next_on, charge.cents) == (12, date(2032, 1, 10), 30000)
    assert '<option value="12" selected>Cada año' in text(client.get("/transactions/1"))
    # The choice stays with a new name.
    client.post("/transactions/1/name", data={"name": "Seguro", "all": "on"})
    assert found(database) == [("Seguro", 12, 1, False)]


def test_an_ended_charge_says_so(client, database):
    add_all(database, ("2030-11-05", "2030-12-05", "2031-01-05"), 999)
    add(database, "2031-03-10", -100, "Otra tienda")
    assert "Cada mes. Ya no llega." in text(client.get("/transactions/1"))


def test_wrong_choices(client, database):
    add(database, "2031-01-10", -30000, "Compañía Falsa")
    add(database, "2031-01-10", -7000, "Transferencia realizada")
    add(database, "2031-01-10", 7000, "Devolución falsa")
    for transaction_id, repeats, status in (
        (1, "4", 400),
        (1, "", 400),
        (2, "1", 400),
        (9, "1", 404),
    ):
        assert choose(client, transaction_id, repeats).status_code == status
    assert database.execute("SELECT count(repeats) FROM transactions").fetchone()[0] == 0
    for transaction_id, shown in ((1, True), (2, False), (3, False)):
        html = text(client.get(f"/transactions/{transaction_id}"))
        assert ("<h2>Se repite</h2>" in html) is shown


def test_names_are_escaped(client, database):
    add_all(database, MONTHLY, [999, 999, 999, 1299], "<b>falsa</b>")
    for path in ("/recurring", "/", "/transactions/1"):
        html = client.get(path).get_data(as_text=True)
        assert "&lt;b&gt;" in html and "<b>" not in html


def test_the_page_works_without_ingress(tmp_path, monkeypatch):
    monkeypatch.setattr(dates, "today", lambda: TODAY)
    client = create_app(tmp_path, allowed_ip=None).test_client()
    assert client.get("/recurring").status_code == 200
