"""Tickets that a Home Assistant automation sends. Every value is invented."""

import base64
import json

import pytest
from test_home import database, home
from test_import import text
from test_tickets import FakeModel, answer, photo, reader, row

from app.main import create_app
from app.tickets import store
from conftest import INGRESS_PATH

__all__ = ["database", "reader"]  # fixtures

TOKEN = "invented-token-0123456789"  # noqa: S105
URL = "/api/intake/ticket"
DATA = {
    "merchant": " Tienda  Falsa ",
    "date": "2031-03-15",
    "time": "18:05",
    "total": "4,00",
    "card_amount": 2.5,
    "payment_method": "card",
    "items": [
        {"name": "Pan", "total": "3,00", "quantity": 2, "unit": "ud", "unit_price": 1.5},
        {"name": "Tomate", "total": 1.35, "quantity": "0,456", "unit": "kg", "unit_price": "2,95"},
        {"name": "Vale", "total": "-0,35"},
    ],
}


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path, intake_token=TOKEN)


def send(client, body, token=TOKEN, address="172.30.32.1"):
    """Send a ticket as Home Assistant does, from its own address and without the ingress path."""
    return client.post(
        URL,
        data=body if isinstance(body, str) else json.dumps(body),
        headers={"X-Intake-Token": token},
        environ_overrides={"REMOTE_ADDR": address, "HTTP_X_INGRESS_PATH": ""},
    )


def result(status, message, ticket=None):
    return {"status": status, "message": message, "ticket": ticket}


def reply(response):
    """Return the answer with normal spaces in the amounts."""
    data = response.json
    return data | {"message": data["message"].replace("\N{NO-BREAK SPACE}", " ")}


def encode(data):
    return base64.b64encode(data).decode()


def test_the_data_of_a_ticket(client, database):
    response = send(client, DATA)
    assert response.status_code == 200
    assert reply(response) == result("saved", "Tienda Falsa, 4,00 €: guardado.", 1)
    ticket = row(database)
    keys = ("status", "file_kind", "merchant", "purchased_on", "purchased_at", "total_cents",
            "card_cents", "payment_method", "model")  # fmt: skip
    assert [ticket[key] for key in keys] == [
        "confirmed", "json", "Tienda Falsa", "2031-03-15", "18:05", 400, 250, "card", None,
    ]  # fmt: skip
    assert [tuple(item)[2:] for item in store.list_items(database, 1)] == [
        ("Pan", "Pan", 2000, "ud", 150, 300),
        ("Tomate", "Tomate", 456, "kg", 295, 135),
        ("Vale", "Vale", None, None, None, -35),
    ]
    html = text(client.get("/tickets/1"))
    assert "Llegó como datos, sin foto." in html and "✓ Guardado" in html
    assert "<img" not in html
    assert json.loads(client.get("/tickets/1/file").data) == DATA
    assert client.get("/tickets/1/photo").status_code == 404


def test_there_is_nothing_to_read_again(client, reader, database):
    send(client, DATA)
    assert "Leer otra vez" not in text(client.get("/tickets/1"))
    assert client.post("/tickets/1/read").status_code == 404
    assert row(database)["status"] == "confirmed"


def test_incomplete_data_waits_for_the_user(client, database):
    message = "Ticket: revísalo en Tickets. Falta el comercio. Falta la fecha. Falta el total."
    nothing = {"merchant": None, "items": None}
    assert reply(send(client, nothing)) == result("needs_review", message, 1)
    message = (
        "Tienda Falsa, 9,00 €: revísalo en Tickets. "
        "Los productos suman 4,00 € y el total es 9,00 €."
    )
    assert reply(send(client, DATA | {"total": 9})) == result("needs_review", message, 2)
    message = "4,00 €: revísalo en Tickets. Falta el comercio."
    assert reply(send(client, DATA | {"merchant": " "})) == result("needs_review", message, 3)
    assert [row(database, number)["status"] for number in (1, 2, 3)] == ["needs_review"] * 3
    assert "3 tickets por revisar" not in home(client)  # There is no transaction yet.
    assert "<h2>Por revisar (3)</h2>" in text(client.get("/tickets"))


def test_the_card_pays_the_total_if_nobody_says_other(client, database):
    send(client, DATA | {"card_amount": None})
    without = {key: value for key, value in DATA.items() if key != "card_amount"}
    send(client, without)
    send(client, without | {"payment_method": "cash"})
    assert [row(database, number)["card_cents"] for number in (1, 2, 3)] == [400, 400, None]


def test_a_photo_goes_to_the_queue(client, reader, database):
    response = send(client, {"content": encode(photo()), "filename": "a.jpg"})
    assert reply(response) == result(
        "reading", "Ticket recibido. Verás el resultado en Tickets.", 1
    )
    assert reader._new.is_set()
    assert (row(database)["status"], row(database)["file_kind"]) == ("queued", "jpg")
    reader._model = FakeModel(answer())
    reader.read_due()
    assert row(database)["status"] == "confirmed"


def test_a_photo_without_ollama(client, database):
    message = "Ticket recibido. Escribe sus datos en Tickets."
    assert reply(send(client, {"content": encode(photo())})) == result("waiting", message, 1)


def test_a_photo_with_its_data(client, reader, database):
    response = send(client, DATA | {"content": encode(photo())})
    assert response.json["status"] == "saved"
    assert (row(database)["status"], row(database)["file_kind"]) == ("confirmed", "jpg")
    assert not reader._new.is_set()
    assert client.get("/tickets/1/photo").status_code == 200
    # The user can still ask the model.
    assert "Leer otra vez" in text(client.get("/tickets/1"))


def test_the_same_ticket_again(client, database):
    send(client, DATA)
    # The order of the fields says nothing.
    again = dict(reversed(DATA.items()))
    assert reply(send(client, again)) == result("repeated", "Ya tenías este ticket.", 1)
    send(client, DATA | {"time": "18:06"})
    file = {"content": encode(photo())}
    first = send(client, file).json["ticket"]
    assert send(client, file).json == result("repeated", "Ya tenías este ticket.", first)
    assert len(store.list_tickets(database)) == 3


def item(**changes):
    return {"items": [DATA["items"][0], {"name": "Pan", "total": 1} | changes]}


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"totla": 1}, "No conocemos «totla»."),
        ({"items": {"a": 1}}, "«items» debe ser una lista de 300 productos como máximo."),
        ({"items": [{"name": "Pan"}] * 301},
         "«items» debe ser una lista de 300 productos como máximo."),
        ({"items": ["Pan"]}, "«items[0]» no es un producto."),
        (item(price=1), "No conocemos «items[1].price»."),
        ({"content": "?"}, "«content» no está en base64."),
        ({"content": None}, "«content» no está en base64."),
        ({"content": encode(b"hola")}, "Usa una foto (JPG, PNG, WebP o HEIC) o un PDF."),
        ({"content": encode(photo()[:200])}, "La foto está dañada."),
    ],
)  # fmt: skip
def test_a_wrong_request_stores_nothing(client, database, tmp_path, changes, message):
    response = send(client, DATA | changes)
    assert (response.status_code, response.json) == (400, result("failed", message))
    assert store.list_tickets(database) == []
    assert list((tmp_path / "files").iterdir()) == []


@pytest.mark.parametrize(
    ("changes", "name"),
    [
        ({"merchant": 5}, "merchant"),
        ({"date": "ayer"}, "date"),
        ({"date": 20310315}, "date"),
        ({"time": "25:00"}, "time"),
        *(({"total": wrong}, "total") for wrong in ("mucho", 1.234, True, 10**9 + 1, [])),
        ({"card_amount": "x"}, "card_amount"),
        ({"payment_method": "bizum"}, "payment_method"),
        ({"payment_method": ["card"]}, "payment_method"),
        (item(name=1), "items[1].name"),
        (item(total="x"), "items[1].total"),
        (item(unit="caja"), "items[1].unit"),
        (item(unit_price="x"), "items[1].unit_price"),
        *((item(quantity=wrong), "items[1].quantity")
          for wrong in ("1 ud", 0, -1, "0,4567", "NaN", "Infinity", True, [], 10**9)),
    ],
)  # fmt: skip
def test_a_value_without_meaning_waits_for_the_user(client, database, changes, name):
    """The data can come from a model, and one wrong value must not lose the ticket."""
    response = send(client, DATA | changes)
    assert (response.status_code, response.json["status"]) == (200, "needs_review")
    assert response.json["message"].endswith(f" No entendemos «{name}».")
    assert response.json["message"].count("No entendemos") == 1
    assert row(database)["status"] == "needs_review"
    if name == "card_amount":
        # The app does not say that the card paid everything.
        assert row(database)["card_cents"] is None


@pytest.mark.parametrize("total", ["4.00", "4,00", "4", "4,00 €", 4, 4.0])
def test_an_amount_can_be_written_in_many_ways(client, database, total):
    assert send(client, DATA | {"total": total}).json["status"] == "saved"
    assert row(database)["total_cents"] == 400


def test_a_pdf_with_its_data(client, database):
    assert send(client, DATA | {"content": encode(b"%PDF-1.4 falso")}).json["status"] == "saved"
    assert row(database)["file_kind"] == "pdf"


def test_an_empty_text_is_the_same_as_nothing(client, database):
    empty = {"time": "", "card_amount": " ", "items": [
        {"name": "", "total": 4, "quantity": "", "unit": "", "unit_price": ""},
    ]}  # fmt: skip
    assert send(client, DATA | empty).json["status"] == "saved"
    assert row(database)["card_cents"] == 400
    assert [tuple(line)[2:] for line in store.list_items(database, 1)] == [
        ("Producto", "Producto", None, None, None, 400)
    ]


def test_the_limits_are_allowed(client, database):
    body = DATA | {"total": 10**9, "items": [{"name": "Pan", "quantity": 1.234}] * 300}
    assert send(client, body).status_code == 200
    assert row(database)["total_cents"] == 10**11
    assert store.list_items(database, 1)[299]["quantity_milli"] == 1234


@pytest.mark.parametrize("body", ["no json", "[]", "{}", "null", '{"filename": "a.jpg"}'])
def test_a_request_without_a_ticket(client, database, body):
    response = send(client, body)
    message = "Falta la foto o los datos del ticket."
    assert (response.status_code, response.json) == (400, result("failed", message))


@pytest.mark.parametrize("token", ["", "wrong", TOKEN + "x"])
def test_a_wrong_token_is_refused(client, database, token):
    response = send(client, DATA, token=token)
    assert (response.status_code, response.json) == (
        401,
        result("failed", "El token no es correcto."),
    )
    assert store.list_tickets(database) == []


def test_who_can_send_a_ticket(client, tmp_path):
    assert send(client, DATA, address="172.30.33.254").status_code == 200
    assert send(client, DATA, address="192.0.2.1").status_code == 403
    # The token opens no other page of the tickets.
    options = {
        "environ_overrides": {"REMOTE_ADDR": "172.30.32.1"},
        "headers": {"X-Intake-Token": TOKEN},
    }
    for path in ("/tickets", "/tickets/1", "/tickets/1/file", URL):
        assert client.get(path, **options).status_code == 403
    without = create_app(tmp_path / "other").test_client()
    assert send(without, DATA).status_code == 404


def test_the_data_is_never_html(client, database):
    bad = "<b>falso</b>"
    send(client, DATA | {"merchant": bad, "items": [{"name": bad, "total": 4}]})
    for path in ("/tickets", "/tickets/1"):
        html = client.get(path).get_data(as_text=True)
        assert "&lt;b&gt;" in html and "<b>" not in html
        assert INGRESS_PATH in html
