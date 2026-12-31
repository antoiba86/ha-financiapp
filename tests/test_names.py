"""The names of the transactions: from the bank, from a rule and from the user."""

import re

import pytest
from test_categories import GROCERIES, RESTAURANTS, UTILITIES, add, database, state
from test_import import text

from app import categorise, db
from app.categorise import Target
from app.main import create_app
from conftest import INGRESS_PATH

__all__ = ["database"]


def name(connection, transaction_id):
    query = "SELECT merchant, bank_merchant FROM transactions WHERE id = ?"
    return tuple(connection.execute(query, (transaction_id,)).fetchone())


def rename(client, transaction_id, new, everywhere=False):
    form = {"name": new} | ({"all": "on"} if everywhere else {})
    return client.post(f"/transactions/{transaction_id}/name?month=2031-02", data=form)


def rules(connection):
    return [
        (row["match_type"], row["pattern"], row["name"], row["category_id"], row["used"])
        for row in categorise.list_rules(connection)
    ]


def test_a_name_for_one_transaction(client, database):
    first, second = add(database, "Tienda falsa"), add(database, "Tienda falsa")
    response = rename(client, first, "  Regalo   de Ana ")
    assert response.status_code == 303
    assert response.headers["Location"] == f"{INGRESS_PATH}/transactions/{first}?month=2031-02"
    assert name(database, first) == ("Regalo de Ana", "Tienda Falsa")
    assert name(database, second) == ("Tienda Falsa", "Tienda Falsa")
    assert rules(database) == []
    page = text(client.get(f"/transactions/{first}"))
    assert "<h2>Regalo de Ana</h2>" in page and "<li>Tienda falsa</li>" in page
    assert "Lo escribiste tú para este movimiento." in page
    assert "Lo escribiste tú" not in text(client.get(f"/transactions/{second}"))
    # The name of the bank removes the own one.
    rename(client, first, "Tienda Falsa")
    assert database.execute("SELECT count(own_name) FROM transactions").fetchone()[0] == 0


def test_a_name_for_the_same_transactions_now_and_later(client, database):
    first, second = add(database, "Tienda falsa"), add(database, "Tienda falsa")
    other, own = add(database, "Otra tienda"), add(database, "Tienda falsa")
    rename(client, own, "Mío")
    page = text(client.get(f"/transactions/{first}"))
    label = "Usarlo siempre para «Tienda Falsa»<small>Tienes 3 movimientos. También los próximos."
    assert f'name="all" checked><span>{label}' in page
    rename(client, first, "La Esquina", everywhere=True)
    later = add(database, "Tienda falsa")
    assert [name(database, item)[0] for item in (first, second, later, other, own)] == [
        "La Esquina", "La Esquina", "La Esquina", "Otra Tienda", "Mío",
    ]  # fmt: skip
    assert rules(database) == [("merchant", "Tienda Falsa", "La Esquina", None, 3)]
    assert "Sale de tu regla «Tienda Falsa»." in text(client.get(f"/transactions/{later}"))
    page = text(client.get("/rules"))
    assert "<small>Comercio</small><small>Nombre: La Esquina</small>" in page
    assert "<small>Categoría:" not in page
    # A second name replaces the first one.
    rename(client, second, "El Rincón", everywhere=True)
    assert rules(database) == [("merchant", "Tienda Falsa", "El Rincón", None, 3)]
    # Without the rule, the name of the bank returns.
    rule = categorise.list_rules(database)[0]["id"]
    assert client.post(f"/rules/{rule}/delete").status_code == 303
    assert name(database, first)[0] == "Tienda Falsa" and name(database, own)[0] == "Mío"


def test_an_own_name_can_become_the_name_of_all(client, database):
    first, second = add(database, "Tienda falsa"), add(database, "Tienda falsa")
    third = add(database, "Tienda falsa")
    rename(client, first, "Mío")
    rename(client, second, "Mío")
    rename(client, third, "Aparte")
    rename(client, first, "Nuestro", everywhere=True)
    assert [name(database, item)[0] for item in (first, second, third)] == [
        "Nuestro", "Nuestro", "Aparte",
    ]  # fmt: skip


def test_the_categories_stay_with_a_new_name(client, database):
    first, second = add(database, "Tienda falsa"), add(database, "Tienda falsa")
    # A category for the name of the bank, then two names, one after the other.
    client.post(f"/transactions/{first}", data={"target": GROCERIES, "all": "on"})
    rename(client, first, "La Esquina", everywhere=True)
    assert rules(database) == [("merchant", "Tienda Falsa", "La Esquina", GROCERIES, 2)]
    # A category for the new name. The newest rule wins.
    client.post(f"/transactions/{first}", data={"target": RESTAURANTS, "all": "on"})
    assert state(database, second) == ("normal", RESTAURANTS, "rule")
    rename(client, first, "El Rincón", everywhere=True)
    later = add(database, "Tienda falsa")
    for item in (first, second, later):
        assert name(database, item)[0] == "El Rincón"
        assert state(database, item) == ("normal", RESTAURANTS, "rule")
    # A name for one transaction does not change its category, also when the rules run again.
    rename(client, second, "Regalo")
    categorise.add_rule(database, "nada", Target(category_id=UTILITIES))
    assert state(database, second) == ("normal", RESTAURANTS, "rule")


def test_the_category_of_a_rule_name_stays_with_an_own_name(client, database):
    first, second = add(database, "Tienda falsa norte"), add(database, "Tienda falsa sur")
    categorise.add_rule(database, "tienda falsa", None, "La Esquina")
    client.post(f"/transactions/{first}", data={"target": GROCERIES, "all": "on"})
    rename(client, second, "Regalo")
    categorise.add_rule(database, "nada", Target(category_id=UTILITIES))
    assert name(database, second)[0] == "Regalo"
    assert state(database, second) == ("normal", GROCERIES, "rule")


def test_a_name_rule_can_read_only_the_bank_text(client, database):
    item = add(database, "Tienda falsa | Referencia oculta")
    categorise.add_rule(database, "referencia oculta", None, "La Esquina")
    client.post(f"/transactions/{item}", data={"target": GROCERIES, "all": "on"})
    rename(client, item, "Regalo")
    categorise.add_rule(database, "nada", Target(category_id=UTILITIES))
    assert state(database, item) == ("normal", GROCERIES, "rule")
    # The name of the rule removes the own one.
    rename(client, item, "La Esquina")
    assert name(database, item)[0] == "La Esquina"
    assert database.execute("SELECT own_name FROM transactions").fetchone()[0] is None


def test_a_renamed_shop_keeps_the_category_of_a_rule_for_the_bank_text(client, database):
    item = add(database, "Tienda falsa | Referencia oculta")
    client.post(f"/transactions/{item}", data={"target": GROCERIES, "all": "on"})
    categorise.add_rule(database, "referencia oculta", Target(category_id=RESTAURANTS))
    rename(client, item, "La Esquina", everywhere=True)
    assert state(database, item) == ("normal", RESTAURANTS, "rule")


def test_the_same_words_with_a_name_keep_the_category(database):
    item = add(database, "Tienda falsa")
    categorise.add_rule(database, "tienda", Target(category_id=GROCERIES))
    categorise.add_rule(database, "tienda", None, "La Esquina")
    assert rules(database) == [("contains", "tienda", "La Esquina", GROCERIES, 1)]
    assert name(database, item)[0] == "La Esquina"


def test_a_category_chosen_by_hand_stays_and_is_followed(client, database):
    item = add(database, "Tienda falsa")
    client.post(f"/transactions/{item}", data={"target": GROCERIES})
    rename(client, item, "La Esquina", everywhere=True)
    assert state(database, item) == ("normal", GROCERIES, "user")
    assert state(database, add(database, "Tienda falsa")) == ("normal", GROCERIES, "merchant")


def test_the_category_of_the_new_name_wins(client, database):
    old, new = add(database, "Tienda falsa"), add(database, "Otra tienda")
    rename(client, old, "Uno", everywhere=True)
    client.post(f"/transactions/{old}", data={"target": GROCERIES, "all": "on"})
    client.post(f"/transactions/{new}", data={"target": RESTAURANTS, "all": "on"})
    rename(client, old, "Otra Tienda", everywhere=True)
    assert state(database, old) == ("normal", RESTAURANTS, "rule")


def test_a_new_name_does_not_bring_back_an_old_category(client, database):
    item = add(database, "Tienda falsa norte")
    client.post(f"/transactions/{item}", data={"target": GROCERIES, "all": "on"})
    categorise.add_rule(database, "norte", Target(category_id=RESTAURANTS))
    rename(client, item, "La Esquina", everywhere=True)
    assert name(database, item)[0] == "La Esquina"
    assert state(database, item) == ("normal", RESTAURANTS, "rule")


@pytest.mark.parametrize("description", ["Transferencia recibida", "Adeudo a su cargo"])
def test_a_transaction_without_a_name_is_renamed_alone(client, database, description):
    first, second = add(database, description), add(database, description)
    page = text(client.get(f"/transactions/{first}"))
    assert "Usarlo siempre" not in page and "El banco no dice de quién es." in page
    assert f'<a href="{INGRESS_PATH}/rules">crea una regla</a>' in page
    before = name(database, second)
    rename(client, first, "Alquiler", everywhere=True)
    assert name(database, first)[0] == "Alquiler" and name(database, second) == before
    assert rules(database) == []


def test_a_rule_gives_a_name_and_a_category(client, database):
    item = add(database, "Adeudo a su cargo | N 2031 Club falso norte")
    form = {"text": "club falso", "name": "El Club", "target": str(UTILITIES)}
    assert client.post("/rules", data=form).headers["Location"] == f"{INGRESS_PATH}/rules"
    later = add(database, "Adeudo a su cargo | N 2032 Club falso sur")
    for number in (item, later):
        assert name(database, number)[0] == "El Club"
        assert state(database, number) == ("normal", UTILITIES, "rule")
    assert rules(database) == [("contains", "club falso", "El Club", UTILITIES, 2)]
    # Only a name: the category of the bank stays.
    shop = add(database, "Mercadona centro")
    client.post("/rules", data={"text": "centro", "name": "El Súper", "target": ""})
    assert name(database, shop)[0] == "El Súper"
    assert state(database, shop) == ("normal", GROCERIES, "bank")
    # Without its category, the rule keeps the name.
    client.post(f"/categories/{UTILITIES}/delete")
    assert ("contains", "club falso", "El Club", None, 2) in rules(database)
    assert name(database, item)[0] == "El Club"
    assert state(database, item) == ("normal", None, None)


def test_the_newest_name_rule_wins(database):
    item = add(database, "Tienda falsa norte")
    categorise.add_rule(database, "norte", None, "Norte")
    categorise.add_rule(database, "falsa", None, "Falsa")
    categorise.add_rule(database, "tienda", Target(category_id=GROCERIES))
    assert name(database, item)[0] == "Falsa"
    # The same words again: the rule keeps its name and is the newest one.
    categorise.add_rule(database, "norte", Target(category_id=RESTAURANTS))
    assert name(database, item)[0] == "Norte"
    assert state(database, item) == ("normal", RESTAURANTS, "rule")


def test_change_the_name_of_several(client, database):
    ids = [add(database, text) for text in ("Uno", "Dos", "Tres")]
    categorise.add_rule(database, "tres", Target(category_id=GROCERIES))
    form = {"id": [ids[0], ids[2], 99], "target": "", "name": "Viaje"}
    location = client.post("/transactions/edit", data=form).headers["Location"]
    assert location == f"{INGRESS_PATH}/transactions?changed=2"
    assert [name(database, item)[0] for item in ids] == ["Viaje", "Dos", "Viaje"]
    assert state(database, ids[0]) == ("normal", None, None)
    assert state(database, ids[2]) == ("normal", GROCERIES, "rule")
    # Both at once, and then only the category.
    client.post("/transactions/edit", data={"id": ids[:2], "target": RESTAURANTS, "name": "Cena"})
    client.post("/transactions/edit", data={"id": ids[1:], "target": UTILITIES, "name": " "})
    assert [name(database, item)[0] for item in ids] == ["Cena", "Cena", "Viaje"]
    assert [state(database, item)[1:] for item in ids] == [
        (RESTAURANTS, "user"), (UTILITIES, "user"), (UTILITIES, "user"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("new", "message"),
    [
        ("", "Escribe un nombre."),
        (" . ", "Escribe un nombre con letras o números."),
        ("x" * 101, "Usa como máximo 100 caracteres en el nombre."),
    ],
)
def test_a_wrong_name_is_explained(client, database, new, message):
    item = add(database, "Tienda falsa")
    response = rename(client, item, new, everywhere=True)
    page = text(response)
    assert response.status_code == 422 and f'role="alert">{message}</p>' in page
    assert name(database, item)[0] == "Tienda Falsa" and rules(database) == []
    assert rename(client, 99, "Nombre").status_code == 404
    assert rename(client, item, "x" * 100).status_code == 303


def test_a_name_is_shown_as_text(client, database):
    item = add(database, "Tienda falsa")
    rename(client, item, "<b>Ana</b>", everywhere=True)
    for page in (f"/transactions/{item}", "/transactions", "/rules", "/", "/transactions/edit"):
        content = text(client.get(page))
        assert "&lt;b&gt;Ana&lt;/b&gt;" in content and "<b>" not in content


def test_the_search_and_the_download_use_the_name(client, database):
    rename(client, add(database, "Tienda falsa"), "La Esquina")
    for words in ("esquina", "falsa"):
        page = text(client.get(f"/transactions?q={words}"))
        assert re.findall(r'<td class="shop"><a [^>]*>(.*?)</a>', page) == ["La Esquina"]
    assert "La Esquina" in client.get("/transactions/export").data.decode()


def test_version_8_keeps_the_names_and_the_rules(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, db.MIGRATIONS[:7])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('A', 'A')")
    connection.execute(
        "INSERT INTO rules (match_type, pattern, words, type, category_id) "
        "VALUES ('merchant', 'Nombre Viejo', 'nombre viejo', 'normal', 1)"
    )
    connection.executemany(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description, "
        "merchant, category_id, category_source, rule_id) "
        "VALUES (1, '2031-01-01', -1, ?, ?, ?, ?, ?)",
        [("Tienda", "Nombre Viejo", 1, "rule", 1), ("Mercadona", None, None, None, None)],
    )
    create_app(tmp_path)
    assert name(connection, 1) == ("Nombre Viejo", "Nombre Viejo")
    assert name(connection, 2) == ("Mercadona", "Mercadona")
    categorise.add_rule(connection, "nada", Target(category_id=2))
    assert name(connection, 1) == ("Nombre Viejo", "Nombre Viejo")
    assert state(connection, 1) == ("normal", 1, "rule")
    assert rules(connection)[1] == ("merchant", "Nombre Viejo", None, 1, 1)
    connection.close()


def buy(client, transaction_id, product):
    form = {"product": product}
    return client.post(f"/transactions/{transaction_id}/product?month=2031-02", data=form)


def test_the_product_of_a_transaction(client, database):
    first, second = add(database, "Bazar falso"), add(database, "Bazar falso")
    assert "<dt>Producto</dt>" not in text(client.get(f"/transactions/{first}"))
    response = buy(client, first, "  Leche   infantil ")
    assert response.status_code == 303
    assert response.headers["Location"] == f"{INGRESS_PATH}/transactions/{first}?month=2031-02"
    products = [row[0] for row in database.execute("SELECT product FROM transactions ORDER BY id")]
    assert products == ["Leche infantil", None]
    page = text(client.get(f"/transactions/{first}"))
    assert "<dt>Producto</dt><dd>Leche infantil</dd>" in page
    assert 'name="product" value="Leche infantil"' in page
    # The shop keeps its name, and the search finds both.
    assert name(database, first) == name(database, second) == ("Bazar Falso", "Bazar Falso")
    for path in ("/transactions?q=LECHE", "/transactions/edit?q=leche", "/transactions?q=bazar"):
        page = text(client.get(path))
        assert page.count("<small>Leche infantil</small>") == 1
        assert page.count("Bazar Falso") == (2 if "bazar" in path else 1)
    assert "<small>Leche infantil</small>" in text(client.get("/"))
    file = client.get("/transactions/export?q=leche").get_data(as_text=True).splitlines()
    assert file[0].endswith(";Texto del banco;Producto")
    assert file[1].endswith(";Bazar falso;Leche infantil") and len(file) == 2

    buy(client, first, " ")
    assert database.execute("SELECT count(product) FROM transactions").fetchone()[0] == 0


def test_a_wrong_product(client, database):
    item = add(database, "Bazar falso")
    assert buy(client, item, "x" * 200).status_code == 303
    response = buy(client, item, "y" * 201)
    assert response.status_code == 422
    assert "Usa como máximo 200 caracteres." in text(response) and "y" * 201 in text(response)
    assert buy(client, 99, "Pan").status_code == buy(client, 99, "y" * 201).status_code == 404
    buy(client, item, "<b>Pan</b>")
    for path in ("/", "/transactions", "/transactions/edit", f"/transactions/{item}"):
        page = client.get(path).get_data(as_text=True)
        assert "&lt;b&gt;Pan" in page and "<b>" not in page
