import re

import pytest
from test_import import text
from test_import_reader import send

from app import categorise, db
from app.categorise import Target, classify_new
from app.main import create_app
from conftest import INGRESS_PATH
from extracts import bbva_xlsx

NOTHING_CHOSEN = "Elige una categoría o escribe un nombre."
GROCERIES, RESTAURANTS, UTILITIES, INCOME, OTHER = 1, 2, 4, 14, 15


@pytest.fixture
def database(client, tmp_path):
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A'), ('Ahorro', 'B')")
    yield connection
    connection.close()


def add(connection, description, cents=-1000, day="2031-02-04", account=1):
    transaction_id = connection.execute(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description) "
        "VALUES (?, ?, ?, ?)",
        (account, day, cents, description),
    ).lastrowid
    classify_new(connection)
    return transaction_id


def state(connection, transaction_id):
    return tuple(
        connection.execute(
            "SELECT type, category_id, category_source FROM transactions WHERE id = ?",
            (transaction_id,),
        ).fetchone()
    )


def choose(client, transaction_id, target, everywhere=False):
    form = {"target": target} | ({"all": "on"} if everywhere else {})
    return client.post(f"/transactions/{transaction_id}", data=form)


def test_the_shop_gives_the_first_category(database):
    assert state(database, add(database, "Mercadona")) == ("normal", GROCERIES, "bank")
    assert state(database, add(database, "Ret. efectivo a debito")) == ("cash", None, "bank")
    assert state(database, add(database, "Tienda falsa")) == ("normal", None, None)


def test_a_choice_for_one_transaction_is_used_for_the_next_ones(client, database):
    first, second = add(database, "Tienda falsa"), add(database, "Tienda falsa")
    assert choose(client, first, RESTAURANTS).status_code == 303
    assert state(database, first) == ("normal", RESTAURANTS, "user")
    # The stored ones do not change without a question.
    assert state(database, second) == ("normal", None, None)
    assert state(database, add(database, "Tienda falsa s.l.")) == (
        "normal",
        RESTAURANTS,
        "merchant",
    )
    # The latest choice counts.
    choose(client, add(database, "Tienda falsa", day="2031-03-01"), "transfer")
    assert state(database, add(database, "Tienda falsa")) == ("transfer", None, "merchant")


def test_transfers_without_a_name_do_not_learn_from_each_other(client, database):
    choose(client, add(database, "Transferencia recibida"), "transfer")
    assert state(database, add(database, "Transferencia recibida")) == ("normal", None, None)


def test_a_choice_for_the_whole_shop_makes_a_rule(client, database):
    first, second, third = (add(database, "Mercadona") for _ in range(3))
    choose(client, third, OTHER)
    choose(client, first, RESTAURANTS, everywhere=True)
    for item in (first, second, third, add(database, "Mercadona")):
        assert state(database, item) == ("normal", RESTAURANTS, "rule")
    page = text(client.get("/rules"))
    assert (
        "<strong>Mercadona</strong><small>Comercio</small><small>Categoría: Restaurantes</small>"
        in page
    )
    assert "<small>4 movimientos</small>" in page
    assert "Sale de tu regla «Mercadona»." in text(client.get(f"/transactions/{second}"))
    # Another choice replaces the rule.
    choose(client, second, OTHER, everywhere=True)
    assert database.execute("SELECT id, category_id FROM rules").fetchall()[0][:] == (2, OTHER)
    # Without the rule, the first category is back.
    assert client.post("/rules/2/delete").status_code == 303
    assert state(database, first) == state(database, third) == ("normal", GROCERIES, "bank")


def test_a_rule_changes_all_except_what_the_user_chose(client, database):
    manual = add(database, "Adeudo banco falso | N 1")
    stored = add(database, "Adeudo banco falso | N 2")
    choose(client, manual, OTHER)
    form = {"text": " Banco   FALSO ", "target": "transfer"}
    assert client.post("/rules", data=form).status_code == 303
    assert state(database, manual) == ("normal", OTHER, "user")
    assert state(database, stored) == ("transfer", None, "rule")
    # A rule wins over the earlier choice.
    assert state(database, add(database, "Adeudo banco falso | N 3")) == ("transfer", None, "rule")
    page = text(client.get("/rules"))
    assert (
        "<strong>Banco FALSO</strong><small>Contiene estas palabras</small>"
        "<small>Categoría: No cuenta</small>" in page
    )


def test_a_rule_reads_the_text_of_the_bank_and_the_newest_wins(client, database):
    item = add(database, "Tienda | Pago con tarjeta | REFERENCIA-ÚNICA")
    categorise.add_rule(database, "referencia unica", Target(category_id=OTHER))
    assert state(database, item) == ("normal", OTHER, "rule")
    categorise.add_rule(database, "tienda", Target(category_id=RESTAURANTS))
    assert state(database, item) == ("normal", RESTAURANTS, "rule")
    # The same words again replace the rule, and it is the newest one.
    categorise.add_rule(database, "Referencia Única", Target(category_id=GROCERIES))
    assert state(database, item) == ("normal", GROCERIES, "rule")
    assert len(categorise.list_rules(database)) == 2


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"text": "-a b-", "target": "9"}, None),
        ({"text": " ab ", "target": "1"}, "Escribe al menos 3 letras o números."),
        ({"text": "...", "target": "1"}, "Escribe al menos 3 letras o números."),
        ({"text": "x" * 41, "target": "1"}, "Usa como máximo 40 caracteres."),
        ({"text": "x" * 40, "target": "1"}, None),
        ({"text": "abc", "target": ""}, NOTHING_CHOSEN),
        ({"text": "abc", "target": "", "name": "Nombre"}, None),
        ({"text": "abc", "target": "1", "name": "-"}, "Escribe un nombre con letras o números."),
        ({"text": "abc", "target": "none"}, NOTHING_CHOSEN),
        (
            {"text": "abc", "target": "99", "name": "Nombre"},
            NOTHING_CHOSEN,
        ),
        ({}, "Escribe al menos 3 letras o números."),
    ],
)
def test_a_wrong_rule_is_explained(client, database, form, message):
    response = client.post("/rules", data=form)
    assert response.status_code == (422 if message else 303)
    assert message is None or message in text(response)
    assert len(categorise.list_rules(database)) == (0 if message else 1)


def test_the_detail_page(client, database):
    item = add(database, "Mercadona <b> | Pago con tarjeta", cents=-1234)
    page = text(client.get(f"/transactions/{item}?account=1&month=2031-02&page=3"))
    assert "<h2>Mercadona</h2>" in page and "-12,34 €" in page and "04/02/2031" in page
    assert "Es una sugerencia por el comercio o el tipo de movimiento." in page
    assert '<option value="1" selected>Supermercado</option>' in page
    assert "<li>Mercadona &lt;b&gt;</li><li>Pago con tarjeta</li>" in page
    assert 'name="all"><span>' in page
    arguments = "?account=1&amp;month=2031-02&amp;page=3"
    assert f'action="{INGRESS_PATH}/transactions/{item}{arguments}"' in page
    assert f'href="{INGRESS_PATH}/transactions{arguments}"' in page
    add(database, "Mercadona")
    page = text(client.get(f"/transactions/{item}"))
    assert 'name="all" checked>' in page and "Tienes 2 movimientos" in page


@pytest.mark.parametrize(
    ("description", "chosen"),
    [
        ("Mercadona", [str(GROCERIES)]),
        ("Ret. efectivo a debito", ["cash"]),
        ("Tienda falsa", []),
    ],
)
def test_the_form_shows_the_current_choice(client, database, description, chosen):
    page = text(client.get(f"/transactions/{add(database, description)}"))
    assert re.findall(r'<option value="(\w+)" selected>', page) == chosen


@pytest.mark.parametrize("query", ["", "?page=x", "?page=0"])
def test_a_page_that_is_not_valid_is_left_out_of_the_way_back(client, database, query):
    item = add(database, "Tienda falsa")
    page = text(client.get(f"/transactions/{item}{query}"))
    assert f'href="{INGRESS_PATH}/transactions">Volver a los movimientos</a>' in page


def test_a_wrong_rule_keeps_the_words(client, database):
    assert 'name="text" value=""' in text(client.get("/rules"))
    page = text(client.post("/rules", data={"text": "banco falso", "target": ""}))
    assert 'name="text" value="banco falso"' in page
    assert '<option value="1">Supermercado</option>' in page


def test_a_choice_returns_to_the_same_list(client, database):
    item = add(database, "Tienda falsa")
    url = f"/transactions/{item}?account=1&month=2031-02&category=none&page=2&other=x"
    location = client.post(url, data={"target": "cash"}).headers["Location"]
    assert location == (f"{INGRESS_PATH}/transactions?account=1&month=2031-02&category=none&page=2")
    assert state(database, item) == ("cash", None, "user")
    assert "La elegiste tú." in text(client.get(f"/transactions/{item}"))
    choose(client, item, "none")
    assert state(database, item) == ("normal", None, "user")


def test_a_wrong_choice_changes_nothing(client, database):
    item = add(database, "Tienda falsa")
    for target in ("", "99", "x"):
        response = choose(client, item, target)
        assert response.status_code == 422
        assert "Elige una categoría." in text(response)
    assert state(database, item) == ("normal", None, None)
    assert client.get("/transactions/99").status_code == 404
    assert choose(client, 99, "none").status_code == 404


def figures(page):
    return dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", page))


def test_refunds_transfers_and_cash_in_the_totals(client, database):
    add(database, "Mercadona", -5000)
    add(database, "Mercadona", 1000)  # a refund
    add(database, "Abono de nómina", 100000)
    add(database, "Tienda falsa", -200)
    add(database, "Tienda falsa", 300)
    page = text(client.get("/transactions"))
    assert figures(page) == {
        "Movimientos": "5",
        "Ingresos": "1.003,00 €",
        "Gastos": "42,00 €",
    }
    assert "Para contar un movimiento o no" not in page
    add(database, "Ret. efectivo a debito", -6000)
    assert "Para contar un movimiento o no" not in text(client.get("/transactions"))
    moved = add(database, "Transferencia realizada | Traspaso entre cuentas", -7000)
    assert figures(text(client.get("/transactions")))["Gastos"] == "172,00 €"
    choose(client, moved, "transfer")
    page = text(client.get("/transactions"))
    assert figures(page) == {
        "Movimientos": "7",
        "Ingresos": "1.003,00 €",
        "Gastos": "102,00 €",
        "De ellos, efectivo sacado": "60,00 €",
        "No cuentan": "-70,00 €",
    }
    assert list(figures(page)) == [
        "Ingresos", "Gastos", "De ellos, efectivo sacado", "No cuentan", "Movimientos",
    ]  # fmt: skip
    assert "Para contar un movimiento o no, ábrelo." in page
    for category, count in (("1", 2), ("none", 2), ("cash", 1), ("transfer", 1), ("x", 7)):
        page = text(client.get(f"/transactions?category={category}"))
        assert figures(page)["Movimientos"] == str(count)
    page = text(client.get("/transactions?category=none"))
    assert '<option value="none" selected>Sin categoría</option>' in page


@pytest.mark.parametrize(("cents", "kind"), [(-5000, "gasto"), (5000, "ingreso")])
def test_a_transaction_can_count_or_not(client, database, cents, kind):
    item = add(database, "Transferencia realizada | Traspaso entre cuentas", cents)
    url = f"/transactions/{item}"
    button = '<button class="secondary" name="target" value="{}">{}</button>'
    page = text(client.get(url))
    assert "<h2>Cuenta en tus totales</h2>" in page
    assert button.format("transfer", "No contar") in page
    client.post(url, data={"target": "transfer"})
    assert state(database, item) == ("transfer", None, "user")
    page = text(client.get(url))
    assert "<h2>No cuenta en tus totales</h2>" in page
    assert button.format("none", f"Contar como {kind}") in page
    client.post(url, data={"target": "none"})
    assert state(database, item) == ("normal", None, "user")


def test_cash_is_chosen_with_the_expenses(client, database):
    page = text(client.get(f"/transactions/{add(database, 'Ret. efectivo a debito')}"))
    assert '<option value="cash" selected>Efectivo sacado</option> </optgroup>' in page
    assert page.count('<option value="cash"') == 1
    page = text(client.get("/rules"))
    assert '<optgroup label="Ni gasto ni ingreso"> <option value="transfer">No cuenta<' in page


def pair_ids(connection):
    return [(pair["out_id"], pair["in_id"]) for pair in categorise.suggest_transfers(connection)]


def test_a_transfer_between_accounts_is_suggested_and_accepted(client, database):
    sent = add(database, "Transferencia realizada | Persona", -5000)
    received = add(database, "Transferencia recibida | Persona", 5000, "2031-02-06", account=2)
    assert "1 posible traspaso entre tus cuentas. Revisar" in text(client.get("/transactions"))
    page = text(client.get("/transfers"))
    assert "<h2>50,00 €</h2>" in page
    assert "<dt>Sale de</dt><dd>Común<small>Persona · 04/02/2031</small></dd>" in page
    assert "<dt>Entra en</dt><dd>Ahorro<small>Persona · 06/02/2031</small></dd>" in page
    assert client.post(f"/transfers/{sent}/{received}", data={"answer": "yes"}).status_code == 303
    assert state(database, sent) == state(database, received) == ("transfer", None, "user")
    assert "No hay posibles traspasos por revisar." in text(client.get("/transfers"))
    assert "posible traspaso" not in text(client.get("/transactions"))


def test_a_refused_pair_is_not_suggested_again(client, database):
    sent = add(database, "Tienda falsa", -5000)
    received = add(database, "Otra", 5000, account=2)
    client.post(f"/transfers/{sent}/{received}", data={"answer": "no"})
    assert pair_ids(database) == []
    assert state(database, sent) == state(database, received) == ("normal", None, None)
    # An answer for a pair that is not suggested changes nothing.
    client.post(f"/transfers/{sent}/{received}", data={"answer": "yes"})
    assert state(database, sent) == ("normal", None, None)


def test_what_is_not_a_transfer(database):
    sent = add(database, "Uno", -5000)
    add(database, "Misma cuenta", 5000)
    add(database, "Otro importe", 5001, account=2)
    add(database, "Seis días", 5000, "2031-02-10", account=2)
    assert pair_ids(database) == []
    late = add(database, "Cinco días", 5000, "2031-02-09", account=2)
    assert pair_ids(database) == [(sent, late)]
    # The closest one is chosen, and each transaction is used once.
    near = add(database, "Dos días", 5000, "2031-02-02", account=2)
    assert pair_ids(database) == [(sent, near)]
    second = add(database, "Dos", -5000, "2031-02-03")
    assert pair_ids(database) == [(second, near), (sent, late)]


def test_pairs_that_the_user_decided_are_not_suggested(client, database):
    sent = add(database, "Tienda falsa", -5000)
    received = add(database, "Otra", 5000, account=2)
    choose(client, received, OTHER)
    assert pair_ids(database) == []
    choose(client, received, "transfer")
    assert pair_ids(database) == [(sent, received)]
    choose(client, sent, "transfer")
    assert pair_ids(database) == []


def names(page):
    return re.findall(r"<summary><span>(.*?)</span>", page)


def test_categories_can_be_added_changed_and_deleted(client, database):
    page = text(client.get("/categories"))
    assert len(names(page)) == 16
    assert names(page)[-2:] == ["Otros", "Ingresos"]
    assert (
        client.post("/categories", data={"name": "  Mis  perros ", "kind": "expense"}).status_code
        == 303
    )
    assert "Mis perros" in names(text(client.get("/categories")))
    item = add(database, "Mercadona")
    client.post("/categories/1", data={"name": "Comida", "kind": "income"})
    assert "Comida" in names(text(client.get("/categories")))[-2:]
    # A category with another name still gets its shops.
    assert state(database, add(database, "Mercadona")) == ("normal", 1, "bank")
    categorise.add_rule(database, "tienda", Target(category_id=1))
    ruled = add(database, "Tienda falsa")
    assert client.post("/categories/1/delete").status_code == 303
    assert "Comida" not in names(text(client.get("/categories")))
    assert state(database, item) == state(database, ruled) == ("normal", None, None)
    assert categorise.list_rules(database) == []
    assert state(database, add(database, "Mercadona")) == ("normal", None, None)


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"name": " ", "kind": "expense"}, "Escribe el nombre de la categoría."),
        ({"name": "x" * 41, "kind": "expense"}, "Usa como máximo 40 caracteres."),
        ({"name": "Uno", "kind": "x"}, "Elige si es de gastos o de ingresos."),
        ({"name": "ropa", "kind": "expense"}, "Ya tienes una categoría con ese nombre."),
    ],
)
@pytest.mark.parametrize("url", ["/categories", "/categories/1"])
def test_a_wrong_category_is_explained(client, database, url, form, message):
    response = client.post(url, data=form)
    assert response.status_code == 422
    assert f'role="alert">{message}</p>' in text(response)
    assert len(categorise.list_categories(database)) == 16


def test_the_longest_name_of_a_category(client, database):
    response = client.post("/categories", data={"name": "a" * 40, "kind": "income"})
    assert (response.status_code, response.headers["Location"]) == (
        303,
        f"{INGRESS_PATH}/categories",
    )
    assert "a" * 40 in names(text(client.get("/categories")))


def test_a_category_without_a_name_field_is_explained(client, database):
    page = text(client.post("/categories", data={"kind": "income"}))
    assert "Escribe el nombre de la categoría." in page


def test_what_does_not_exist(client, database):
    assert client.post("/categories/99", data={"name": "A", "kind": "income"}).status_code == 404
    assert client.post("/categories/99/delete").status_code == 404
    assert client.post("/rules/99/delete").status_code == 404


def test_an_import_is_classified(client, database):
    send(client, bbva_xlsx())
    client.application.extensions["import_reader"].wait()
    plan = re.search(r'name="plan" value="(\w+)"', text(client.get("/import/1")))[1]
    client.post("/import/1/confirm", data={"plan": plan})
    rows = database.execute("SELECT merchant, category_id FROM transactions ORDER BY id")
    assert [tuple(row) for row in rows] == [("Cafe Inventado", None)] * 2 + [("Nómina", INCOME)]


def test_an_update_classifies_the_stored_transactions(tmp_path):
    db.migrate(tmp_path / "finance.db", db.MIGRATIONS[:3])
    connection = db.connect(tmp_path / "finance.db")
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'A')")
    connection.execute(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description) "
        "VALUES (1, '2031-02-04', -1, 'Mercadona 12345')"
    )
    create_app(tmp_path)
    row = connection.execute("SELECT merchant, raw_description FROM transactions").fetchone()
    assert tuple(row) == ("Mercadona", "Mercadona 12345")
    assert state(connection, 1) == ("normal", GROCERIES, "bank")
    connection.close()


@pytest.mark.parametrize("own", [None, "inversiones"])
def test_version_6_counts_what_the_app_left_out(tmp_path, own):
    path = tmp_path / "finance.db"
    db.migrate(path, db.MIGRATIONS[:5])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('A', 'A')")
    if own:
        connection.execute("INSERT INTO categories (name, kind) VALUES (?, 'expense')", (own,))
    connection.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description, "
        "merchant, type, category_source, bank_type) "
        "VALUES (1, '2031-01-01', 1, ?, 'X', ?, ?, ?)",
        [
            ("Transferencia realizada | Traspaso entre cuentas", "transfer", "bank", None),
            ("Fondo falso", "transfer", "bank", "BUY"),
            ("Fondo falso", "transfer", "bank", "SELL"),
            ("Fondo falso", "transfer", "user", "BUY"),
            ("Fondo falso", "transfer", "rule", None),
            ("Ret. efectivo a debito", "cash", "bank", None),
        ],
    )
    create_app(tmp_path)
    names = connection.execute("SELECT id FROM categories WHERE name = 'Inversiones'").fetchall()
    assert len(names) == 1
    assert [state(connection, number) for number in range(1, 7)] == [
        ("normal", None, None),
        ("normal", names[0][0], "bank"),
        ("normal", INCOME, "bank"),
        ("transfer", None, "user"),
        ("transfer", None, "rule"),
        ("cash", None, "bank"),
    ]
    connection.close()


def test_a_rule_reads_the_bank_text_of_a_new_transaction(database):
    categorise.add_rule(database, "referencia oculta", Target(category_id=RESTAURANTS))
    item = add(database, "Tienda falsa | Referencia oculta")
    assert state(database, item) == ("normal", RESTAURANTS, "rule")


def test_version_7_names_the_company_of_a_direct_debit(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, db.MIGRATIONS[:6])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('A', 'A')")
    connection.execute(
        "INSERT INTO rules (match_type, pattern, words, type, category_id) VALUES "
        "('merchant', 'A Su Cargo', 'a su cargo', 'normal', 1), "
        "('contains', 'tienda', 'tienda', 'normal', 2)"
    )
    wrong = "A Su Cargo"
    connection.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description, "
        "merchant, type, category_id, category_source, rule_id) "
        "VALUES (1, '2031-01-01', -1, ?, ?, ?, ?, ?, ?)",
        [
            (
                "Adeudo a su cargo | N 1 DIGI SPAIN TELECOM SA  CPVR",
                wrong,
                "normal",
                None,
                None,
                None,
            ),
            ("Adeudo a su cargo | N 2 Club falso", wrong, "normal", 3, "user", None),
            ("Adeudo a su cargo | N 3 Club falso", wrong, "normal", None, None, None),
            ("Adeudo a su cargo | N 4 Gimnasio falso", wrong, "normal", 1, "rule", 1),
            ("Adeudo a su cargo | N 5 Tienda falsa", wrong, "normal", 2, "rule", 2),
            ("Adeudo a su cargo | N 6 Otra cuenta", wrong, "transfer", None, "user", None),
            ("Adeudo de cuotas | N 7 Coro falsoCPVR", "Coro Falsocpvr", "normal", None, None, None),
            ("Adeudo a su cargo", wrong, "normal", 3, "user", None),
            ("Adeudo a su cargo", wrong, "normal", None, None, None),
            ("Adeudo banco falso | N 8", "Mi Nombre", "normal", 1, "rule", 1),
        ],
    )
    before = [row[0] for row in connection.execute("SELECT raw_description FROM transactions")]
    create_app(tmp_path)
    names = [row[0] for row in connection.execute("SELECT merchant FROM transactions ORDER BY id")]
    assert names == [
        "Digi",
        "Club Falso",
        "Club Falso",
        "Gimnasio Falso",
        "Tienda Falsa",
        "Otra Cuenta",
        "Coro Falso",
        "Recibo",
        "Recibo",
        "Mi Nombre",
    ]
    assert [state(connection, number) for number in range(1, 11)] == [
        ("normal", UTILITIES, "bank"),
        ("normal", 3, "user"),
        # It follows the choice for the same company.
        ("normal", 3, "merchant"),
        ("normal", 1, "user"),
        ("normal", 2, "rule"),
        ("transfer", None, "user"),
        ("normal", None, None),
        ("normal", 3, "user"),
        # A debit without a name follows nobody.
        ("normal", None, None),
        ("normal", 1, "rule"),
    ]
    assert before == [
        row[0] for row in connection.execute("SELECT raw_description FROM transactions")
    ]
    connection.close()


def test_cash_is_not_suggested_as_a_transfer(client, database):
    add(database, "Ret. efectivo a debito", -5000)
    received = add(database, "Otra", 5000, account=2)
    assert pair_ids(database) == []
    # One side that is already a transfer still looks for the other one.
    sent = add(database, "Transferencia realizada | Traspaso entre cuentas", -5000)
    assert pair_ids(database) == [(sent, received)]


def test_the_list_of_suggestions_has_a_limit(database, monkeypatch):
    monkeypatch.setattr(categorise, "MAX_SUGGESTIONS", 1)
    for cents in (1000, 2000):
        add(database, "Sale", -cents)
        add(database, "Entra", cents, account=2)
    assert len(pair_ids(database)) == 1
