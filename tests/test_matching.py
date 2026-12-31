"""Tickets and their bank charges. Every shop and amount is invented."""

from datetime import date

import pytest
from test_home import add, database, figure, home
from test_import import text

from app import db, imports, matching
from app.importers.extract import detect_layout, parse_extract
from app.importers.readers import read_table
from app.main import create_app
from app.matching import State, looks_alike
from app.tickets import store
from app.tickets.reading import Item, Ticket
from extracts import bbva_xlsx

__all__ = ["database"]  # fixture

SHOP = "Panadería Inventada"
ITEMS = (
    Item("PAN", 300, name="Pan"),
    Item("TOMATE", 150, name="Tomate"),
    Item("VALE", -50, name="Vale"),
)


@pytest.fixture
def ticket(app, database):
    """Save a ticket of 4 euros as the user or a program does. Return its id."""
    count = 0

    def save(day=10, cents=400, shop=SHOP, card=None, payment="card", month=3):
        nonlocal count
        count += 1
        data = Ticket(shop, date(2031, month, day), None, cents, card, payment, ITEMS)
        files = app.config["FILES"]
        return store.add_ticket(database, files, b"%d" % count, "json", (data, "confirmed"))

    return save


def pay(database, day, cents=-400, name="PANADERIA INVENTADA SL"):
    """Add a charge as an import does."""
    add(database, f"2031-03-{day:02}", cents, name)
    with db.transaction(database):
        matching.link_clear(database)


def links(database):
    rows = database.execute("SELECT * FROM ticket_matches ORDER BY ticket_id")
    return [tuple(row) for row in rows]


def names(database):
    return {key: state.name for key, state in matching.read_states(database).items()}


def answer(client, ticket_id, value, transaction=None):
    response = client.post(
        f"/tickets/{ticket_id}/charge", data={"answer": value, "transaction": transaction}
    )
    assert response.status_code == 303
    assert response.headers["Location"].endswith(f"/tickets/{ticket_id}")


@pytest.mark.parametrize(
    ("shop", "merchant", "alike"),
    [
        ("Panadería Inventada", "PANADERIA INVENTADA SL", True),
        ("Media Falso", "MEDIAFALSO 1234", True),
        ("Mediafalso", "Compra Media Falso", True),
        ("Tres", "Tres Centro 0042", True),
        ("Zapatos Inventados Norte", "Zapatos del Sur", True),
        ("Supermercado Falso", "Supermercado Otro", False),
        ("Supermercado", "Supermercado", False),
        ("Bar 24", "Tienda 24", False),
        ("Tres", "Centro Tresillo", False),
        ("Sol Uno", "Sol Dos", False),
        ("Casa Uno", "Casa Dos", True),
        ("Ab Cde", "Tabcdef", True),
        ("Ab Cd", "Tabcdef", False),
        ("Casa", "La casa", True),
        ("", "Casa", False),
        ("Casa", "", False),
    ],
)
def test_the_names_of_a_shop(shop, merchant, alike):
    assert looks_alike(shop, merchant) is alike
    assert looks_alike(merchant, shop) is alike


@pytest.mark.parametrize("first", ["ticket", "charge"])
def test_both_orders_give_the_link(database, ticket, first):
    if first == "ticket":
        ticket()
        assert names(database) == {1: "waiting"}
        pay(database, 12)
    else:
        pay(database, 12)
        ticket()
    assert links(database) == [(1, 1, "auto")]
    assert matching.read_states(database) == {1: State("linked", 400)}


@pytest.mark.parametrize(
    ("day", "state"),
    [(8, "waiting"), (9, "linked"), (10, "linked"), (15, "linked"), (16, "ask"), (25, "ask"),
     (26, "late")],
)  # fmt: skip
def test_the_days_between_a_ticket_and_its_charge(database, ticket, day, state):
    ticket()
    pay(database, day)
    assert names(database) == {1: state}


def test_a_ticket_is_late_after_a_newer_charge(database, ticket):
    ticket()
    assert names(database) == {1: "waiting"}
    pay(database, 25, -1)
    assert names(database) == {1: "waiting"}
    pay(database, 26, -1)
    assert names(database) == {1: "late"}


def test_a_different_amount_or_sign_is_no_candidate(database, ticket):
    ticket()
    pay(database, 10, -401)
    pay(database, 10, 400)
    assert matching.find_candidates(database) == []


def test_the_card_amount_is_the_charge(database, ticket):
    """Points paid a part of the ticket."""
    ticket(card=250)
    pay(database, 10, -400)
    assert links(database) == []
    pay(database, 10, -250)
    assert links(database) == [(1, 2, "auto")]


def test_a_return_is_money_that_comes_in(database, ticket):
    ticket(cents=-400)
    pay(database, 12, 400)
    assert links(database) == [(1, 1, "auto")]


def test_another_name_is_a_question(client, database, ticket):
    ticket()
    pay(database, 11, name="Grupo Raro")
    assert names(database) == {1: "ask"}
    page = text(client.get("/tickets/1"))
    assert "¿Es este?" in page and "Grupo Raro" in page and "11/03/2031 · Común" in page
    assert "<h2>Por unir a su cargo (1)</h2>" in text(client.get("/tickets"))
    assert "1 ticket por unir a su cargo" in home(client)
    answer(client, 1, "link", 1)
    assert links(database) == [(1, 1, "user")]
    page = text(client.get("/tickets/1"))
    assert "Lo elegiste tú." in page and "¿Es este?" not in page
    assert "por unir a su cargo" not in home(client)


def test_an_answer_teaches_the_name_of_the_bank(client, database, ticket):
    ticket()
    ticket(day=3, cents=700)
    pay(database, 11, name="Grupo Raro")
    pay(database, 4, -700, name="Grupo Raro")
    assert names(database) == {1: "ask", 2: "ask"}
    answer(client, 1, "link", 1)
    # The other ticket of the shop needs no answer.
    assert links(database) == [(1, 1, "user"), (2, 2, "auto")]
    ticket(shop="Otra Cosa", cents=900)
    pay(database, 11, -900, name="Grupo Raro")
    assert names(database)[3] == "ask"


def test_a_name_that_says_nothing_teaches_nothing(client, database, ticket):
    ticket()
    pay(database, 10, name="Transferencia realizada")
    answer(client, 1, "link", 1)
    ticket(cents=900)
    pay(database, 10, -900, name="Transferencia realizada")
    assert names(database) == {1: "linked", 2: "ask"}


def test_two_equal_charges_are_a_question(client, database, ticket):
    pay(database, 11)
    pay(database, 10)
    ticket()
    found = matching.find_candidates(database)
    assert [(one.transaction_id, one.days, one.same_shop) for one in found] == [
        (2, 0, True), (1, 1, True),
    ]  # fmt: skip
    assert links(database) == []
    page = text(client.get("/tickets/1"))
    assert "¿Cuál es?" in page and page.count("Es este</button>") == 2 and "Ninguno" in page


def test_the_same_shop_is_the_first_suggestion(database, ticket):
    ticket()
    pay(database, 10, name="Otra")
    pay(database, 18)
    found = matching.find_candidates(database)
    assert [(one.transaction_id, one.same_shop) for one in found] == [(2, True), (1, False)]


def test_a_new_name_and_the_name_of_the_bank_both_count(database, ticket):
    ticket()
    ticket(cents=900, shop="Kiosco Falso")
    add(database, "2031-03-10", -400)
    add(database, "2031-03-10", -900, "Grupo raro")
    database.execute("UPDATE transactions SET merchant = 'Pan de casa' WHERE id = 1")
    database.execute("UPDATE transactions SET bank_merchant = 'Inventada' WHERE id = 1")
    database.execute("UPDATE transactions SET merchant = 'Kiosco Falso' WHERE id = 2")
    with db.transaction(database):
        matching.link_clear(database)
    assert links(database) == [(1, 1, "auto"), (2, 2, "auto")]


def test_two_tickets_for_one_charge_are_a_question(database, ticket):
    ticket()
    ticket()
    pay(database, 10)
    assert names(database) == {1: "ask", 2: "ask"}


def test_the_shop_decides_between_two_charges(database, ticket):
    ticket()
    add(database, "2031-03-10", -400, "Otra tienda rara")
    pay(database, 12)
    assert links(database) == [(1, 2, "auto")]


def test_a_charge_has_one_ticket(client, database, ticket):
    ticket()
    pay(database, 10)
    ticket()
    assert links(database) == [(1, 1, "auto")]
    answer(client, 2, "link", 1)
    assert links(database) == [(1, 1, "auto")]
    assert not matching.link(database, 2, 1)
    # A ticket that has a charge already keeps it.
    pay(database, 11, name="Otra")
    assert not matching.link(database, 1, 2)
    assert links(database) == [(1, 1, "auto")]


def test_a_refused_charge_does_not_come_back(client, database, ticket):
    ticket()
    pay(database, 10)
    assert "Coinciden el importe, la fecha y el comercio." in text(client.get("/tickets/1"))
    answer(client, 1, "refuse")
    pay(database, 10, -1)
    assert links(database) == [] and names(database) == {1: "waiting"}
    # The user can still choose it.
    assert [row["id"] for row in matching.list_nearby(database, 1)] == [1, 2]
    answer(client, 1, "link", 1)
    assert links(database) == [(1, 1, "user")]


def test_refuse_every_suggestion(client, database, ticket):
    pay(database, 10)
    pay(database, 11)
    pay(database, 10, -900, name="Otro")
    ticket()
    ticket(cents=900)
    assert names(database) == {1: "ask", 2: "ask"}
    answer(client, 1, "refuse")
    assert names(database) == {1: "waiting", 2: "ask"}
    refused = database.execute("SELECT * FROM refused_matches").fetchall()
    assert [tuple(row) for row in refused] == [(1, 1), (1, 2)]


def test_a_ticket_without_a_charge(client, database, ticket):
    ticket()
    pay(database, 28, -1)
    page = text(client.get("/tickets/1"))
    assert "⚠ El cargo de 4,00 € no aparece" in page
    assert "⚠ Su cargo no aparece" in text(client.get("/tickets"))
    answer(client, 1, "never")
    assert names(database) == {1: "none"}
    assert "Este ticket no tiene cargo en el banco." in text(client.get("/tickets/1"))
    pay(database, 10)
    assert links(database) == []
    answer(client, 1, "expect")
    assert links(database) == [(1, 2, "auto")]


def test_choosing_a_charge_ends_that_answer(client, database, ticket):
    ticket()
    answer(client, 1, "never")
    pay(database, 10)
    answer(client, 1, "link", 1)
    answer(client, 1, "refuse")
    assert names(database) == {1: "waiting"}


def test_cash_and_points_have_no_charge(client, database, ticket):
    ticket(payment="cash")
    ticket(card=0)
    pay(database, 10)
    assert matching.read_states(database) == {1: State("cash"), 2: State("none")}
    assert links(database) == []
    assert "Pagado en efectivo. Ese dinero ya contó al sacarlo del cajero." in text(
        client.get("/tickets/1")
    )
    page = text(client.get("/tickets/2"))
    assert "Este ticket no tiene cargo en el banco." in page and "Buscar su cargo" not in page
    # The withdrawal is not the charge of a ticket.
    ticket(cents=5000)
    pay(database, 10, -5000, "Retirada de efectivo en cajero | Cajero falso")
    database.execute("UPDATE transactions SET type = 'cash' WHERE amount_cents = -5000")
    assert names(database)[3] == "waiting"
    assert matching.list_nearby(database, 3)[0]["amount_cents"] == -400


def test_the_charges_to_choose(client, database, ticket):
    ticket()
    for day, cents in ((2, -400), (3, -390), (28, -900), (10, 400), (12, -402)):
        pay(database, day, cents, "Otra")
    add(database, "2031-04-24", -100, "Otra")
    add(database, "2031-04-25", -400, "Otra")
    assert [row["id"] for row in matching.list_nearby(database, 1)] == [5, 2, 6, 3]
    # A charge out of the list cannot be chosen.
    for wrong in (1, 4, 7, 99, "x", None):
        answer(client, 1, "link", wrong)
    assert links(database) == []
    answer(client, 1, "link", 3)
    assert links(database) == [(1, 3, "user")]


def test_the_list_of_charges_has_an_end(database, ticket):
    ticket()
    database.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description, merchant) "
        "VALUES (1, '2031-03-10', ?, 'x', 'x')",
        [(-number,) for number in range(1, 40)],
    )
    assert len(matching.list_nearby(database, 1)) == 30


def test_an_unknown_answer(client, database, ticket):
    ticket()
    assert client.post("/tickets/1/charge", data={"answer": "x"}).status_code == 400
    assert client.post("/tickets/9/charge", data={"answer": "never"}).status_code == 404


def test_a_correction_changes_the_link_of_the_app_only(client, database, ticket):
    ticket()
    pay(database, 10)
    pay(database, 10, -900)
    form = {"merchant": SHOP, "date": "2031-03-10", "total": "9,00", "payment": "card"}
    client.post("/tickets/1", data=form)
    assert links(database) == [(1, 2, "auto")]
    client.post("/tickets/1", data=form | {"date": "2031-03-01"})
    assert links(database) == [] and names(database) == {1: "ask"}
    answer(client, 1, "link", 1)
    client.post("/tickets/1", data=form | {"payment": "cash"})
    assert links(database) == [(1, 1, "user")]


def test_a_ticket_to_review_waits(database, app):
    data = Ticket(SHOP, date(2031, 3, 10), None, 400, None, "card", ())
    store.add_ticket(database, app.config["FILES"], b"x", "json", (data, "needs_review"))
    pay(database, 10)
    assert links(database) == [] and names(database) == {}
    store.save_user_ticket(database, 1, data)
    assert links(database) == [(1, 1, "auto")]


def test_an_import_links_and_its_undo_forgets(app, database, ticket):
    ticket(day=2, month=2, cents=250, shop="Café Inventado")
    table = read_table(bbva_xlsx())
    layout = detect_layout(table)
    files = app.config["FILES"]
    draft_id = imports.create_draft(database, 1, "a.xlsx", bbva_xlsx())
    draft = database.execute("SELECT * FROM import_drafts WHERE id = ?", (draft_id,)).fetchone()
    plan = imports.make_plan(database, 1, parse_extract(table, layout))
    with db.transaction(database):
        batch = imports.save_import(database, files, draft, table, layout, plan, ())
    # Two coffees of the same price are a question.
    assert names(database) == {1: "ask"}
    assert matching.link(database, 1, matching.find_candidates(database)[0].transaction_id)
    assert imports.undo_import(database, files, batch)
    assert links(database) == [] and names(database) == {1: "waiting"}


def test_the_app_links_old_tickets_when_it_starts(app, database, ticket, tmp_path):
    ticket()
    add(database, "2031-03-10", -400, "Panaderia Inventada")
    assert links(database) == []
    create_app(tmp_path)
    assert links(database) == [(1, 1, "auto")]


def test_a_ticket_never_changes_the_spending(client, database, ticket):
    pay(database, 5, -1000, "Otra")
    before = home(client)
    assert figure(before, "Gastos") == "10,00 €" and "Pendiente del banco" not in before
    ticket()
    ticket(cents=250, shop="Kiosco Falso", day=11)
    ticket(cents=990, payment="cash")
    page = home(client)
    assert figure(page, "Gastos") == "10,00 €"
    assert figure(page, "Pendiente del banco") == "6,50 €"
    assert "2 tickets sin cargo todavía. No está en tus gastos." in page
    page = text(client.get("/tickets"))
    assert "Son 6,50 €. Contarán en tus gastos cuando llegue el cargo." in page
    assert "<h2>Pendientes del banco (2)</h2>" in page and "Pagado en efectivo" in page
    pay(database, 12)
    page = home(client)
    assert figure(page, "Gastos") == "14,00 €"
    assert figure(page, "Pendiente del banco") == "2,50 €"
    assert "✓ Unido a su cargo" in text(client.get("/tickets"))


def test_an_old_month_shows_no_pending_tickets(client, database, ticket):
    pay(database, 5, -1000, "Otra")
    add(database, "2031-02-05", -1000, "Otra")
    ticket()
    assert "Pendiente del banco" in home(client, "2031-03")
    assert "Pendiente del banco" not in home(client, "2031-02")


def test_the_transaction_shows_its_ticket(client, database, ticket):
    ticket()
    pay(database, 10)
    page = text(client.get("/transactions/1"))
    assert "<h2>Ticket</h2>" in page and "Ver el ticket" in page
    assert '<span>Vale</span><span class="amount">-0,50 €</span>' in page
    page = text(client.get("/transactions"))
    assert "<small>Pan, Tomate</small>" in page
    assert "Panaderia Inventada" in text(client.get("/transactions?q=tomate"))
    assert "Ningún movimiento coincide" in text(client.get("/transactions?q=vale"))
    assert "Pan, Tomate" in client.get("/transactions/export").get_data(as_text=True)
    # What the user wrote is more important.
    database.execute("UPDATE transactions SET product = 'Merienda'")
    page = text(client.get("/transactions"))
    assert "<small>Merienda</small>" in page and "Tomate" not in page


def test_deleting_a_ticket_keeps_the_charge(client, database, ticket):
    ticket()
    pay(database, 10)
    client.post("/tickets/1/delete")
    assert links(database) == []
    assert database.execute("SELECT count(*) FROM transactions").fetchone()[0] == 1
    assert "<h2>Ticket</h2>" not in text(client.get("/transactions/1"))
