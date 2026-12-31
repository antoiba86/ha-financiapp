"""Tickets of shops. Every photo and every answer of the model is invented."""

import io
import json
import logging
import re
import threading
from datetime import date

import httpx
import pytest
from PIL import Image
from test_home import TODAY, add, database, home
from test_import import text

from app import db
from app.main import create_app
from app.options import Options, read_options
from app.tickets import model as ollama
from app.tickets import store
from app.tickets.model import BadAnswerError, Model, UnavailableError
from app.tickets.photos import MAX_SIDE, PhotoError, file_kind, open_photo, read_pdf, to_jpeg
from app.tickets.queue import TicketReader, read_best
from app.tickets.reading import (
    Item,
    Ticket,
    clean_name,
    list_problems,
    read_amount,
    read_answer,
    read_date,
    read_quantity,
    read_time,
    repair,
)
from conftest import INGRESS_PATH

__all__ = ["database"]  # fixture


def photo(width=30, height=60, kind="JPEG", colour="white", **options):
    output = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(output, kind, **options)
    return output.getvalue()


def pdf(content=b"", picture=None):
    """Return a small PDF with this text or this JPEG."""
    resources = b"/Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    ]
    if picture:
        resources, content = b"/XObject << /Im1 5 0 R >>", b"q 30 0 0 60 0 0 cm /Im1 Do Q"
    objects.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Contents 4 0 R "
        b"/Resources << " + resources + b" >> >>"
    )
    objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
    if picture:
        objects.append(
            b"<< /Type /XObject /Subtype /Image /Width 30 /Height 60 /ColorSpace /DeviceRGB "
            b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n%s\nendstream"
            % (len(picture), picture)
        )
    data, places = b"%PDF-1.4\n", []
    for number, item in enumerate(objects, 1):
        places.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    start = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    data += b"".join(b"%010d 00000 n \n" % place for place in places)
    return data + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (
        len(objects) + 1,
        start,
    )


def line(name, total, quantity=None, unit=None, unit_price=None):
    return {
        "raw_name": name, "total": total, "quantity": quantity, "unit": unit,
        "unit_price": unit_price,
    }  # fmt: skip


def answer(**changes):
    return json.dumps(
        {
            "merchant": "Tienda Falsa",
            "date": "15/03/2031",
            "time": "18:05",
            "items": [
                line("2 PAN FALSO", "3,00", "2", "ud", "1,50"),
                line("0,456 TOMATE", "1,35", "0,456", "kg", "2,95"),
                line("DESCUENTO", "-0,35"),
            ],
            "total": "4,00",
            "card_amount": "4,00",
            "payment_method": "card",
        }
        | changes
    )


class FakeModel:
    """Give these answers, one after the other. The last one stays."""

    name = "falso:1b"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sources = []

    def read(self, source):
        self.sources.append(source)
        result = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def reader(app, database):
    """The queue of the app, with a model but without its own thread."""
    reader = TicketReader(app.config["DATABASE"], app.config["FILES"], FakeModel(answer()))
    app.extensions["ticket_reader"] = reader
    return reader


def upload(client, *files):
    data = {"file": [(io.BytesIO(file), f"IMG_{n}.jpg") for n, file in enumerate(files)]}
    return client.post("/tickets", data=data)


def read(client, reader, *answers, file=None):
    """Upload one ticket and read it with these answers."""
    reader._model = FakeModel(*answers)
    response = upload(client, file or photo())
    reader.read_due()
    return response.headers["Location"].removeprefix(INGRESS_PATH)


def row(database, ticket_id=1):
    return dict(store.find_ticket(database, ticket_id))


# The files


def test_the_kind_comes_from_the_bytes():
    kinds = {kind: file_kind(photo(kind=name)) for kind, name in KINDS.items()}
    assert kinds == {kind: kind for kind in KINDS}
    assert file_kind(pdf()) == "pdf"
    for wrong in (b"", b"GIF89a", b"RIFF0000WAVE", b"0000ftypisom", b"<svg>", b"%PD"):
        with pytest.raises(PhotoError, match=r"^Usa una foto \(JPG, PNG, WebP o HEIC\) o un PDF.$"):
            file_kind(wrong)


KINDS = {"jpg": "JPEG", "png": "PNG", "webp": "WEBP", "heic": "HEIF"}


@pytest.mark.parametrize("kind", KINDS.values())
def test_every_format_opens(kind):
    assert open_photo(photo(kind=kind)).size == (30, 60)


def test_a_photo_is_upright_and_small():
    exif = Image.Exif()
    exif[0x0112] = 6  # The camera was on its side.
    assert open_photo(photo(60, 30, exif=exif)).size == (30, 60)
    assert open_photo(photo(1000, 4000)).size == (480, MAX_SIDE)
    assert open_photo(photo(kind="PNG", width=MAX_SIDE, height=10)).size == (MAX_SIDE, 10)


def test_a_turn_goes_to_the_right():
    picture = Image.new("RGB", (40, 80), "white")
    picture.paste("black", (0, 0, 40, 20))  # The top is black.
    turned = Image.open(io.BytesIO(to_jpeg(picture, 90)))
    assert turned.size == (80, 40)
    assert turned.getpixel((75, 20))[0] < 50 and turned.getpixel((5, 20))[0] > 200
    assert Image.open(io.BytesIO(to_jpeg(picture))).size == (40, 80)


def test_a_wrong_photo(monkeypatch):
    with pytest.raises(PhotoError, match=r"^La foto está dañada\.$"):
        open_photo(photo()[:200])
    monkeypatch.setattr("app.tickets.photos.MAX_PIXELS", 1800)
    assert open_photo(photo()).size == (30, 60)
    with pytest.raises(PhotoError, match=r"^La foto es demasiado grande\.$"):
        open_photo(photo(30, 61))


def test_a_pdf_gives_its_text_or_its_picture():
    words = b"TIENDA FALSA PAN 1,50 LECHE 2,00 TOTAL 3,50 EUROS"
    assert read_pdf(pdf(b"BT /F1 12 Tf 10 100 Td (" + words + b") Tj ET")) == words.decode()
    assert read_pdf(pdf(picture=photo())).size == (30, 60)
    with pytest.raises(PhotoError, match=r"^Este PDF no tiene texto ni fotos\.$"):
        read_pdf(pdf(b"BT /F1 12 Tf 10 100 Td (corto) Tj ET"))
    with pytest.raises(PhotoError, match=r"^No se puede leer este PDF\.$"):
        read_pdf(b"%PDF-1.4 nothing")


# The answer of the model


@pytest.mark.parametrize(
    ("value", "cents"),
    [
        ("1,25", 125), ("-0,40", -40), ("12,50-A", -1250), ("12,50-", -1250), (",00", 0),
        ("-,50", -50), ("0,00 D", 0), ("€ 80,25", 8025), ("1.234,56", 123456), ("14.35", 1435),
        ("- 3,00", -300), ("12", 1200), ("3,00.", 300), ("", None), ("nada", None), (None, None),
        (5, None), ("1,2,3", None),
    ],
)  # fmt: skip
def test_read_amount(value, cents):
    assert read_amount(value) == cents


@pytest.mark.parametrize(
    ("value", "milli"),
    [("0,370", 370), ("0.370", 370), ("2", 2000), ("3 x", 3000), ("1.250", 1250), ("", None),
     (None, None), (2, None)],
)  # fmt: skip
def test_read_quantity(value, milli):
    assert read_quantity(value) == milli


@pytest.mark.parametrize(
    ("value", "day"),
    [
        ("15/03/2031", date(2031, 3, 15)), ("15.03.31", date(2031, 3, 15)),
        ("5-3-2031 10:00", date(2031, 3, 5)), ("2031-03-15 18:05", date(2031, 3, 15)),
        ("31/02/2031", None), ("03/2031", None), ("", None), (None, None), (15032031, None),
    ],
)  # fmt: skip
def test_read_date(value, day):
    assert read_date(value) == day


@pytest.mark.parametrize(
    ("value", "time"),
    [("18:05", "18:05"), ("8:39:23", "08:39"), ("23:59", "23:59"), ("24:00", None),
     ("10:60", None), ("", None), (None, None)],
)  # fmt: skip
def test_read_time(value, time):
    assert read_time(value) == time


@pytest.mark.parametrize(
    ("raw_name", "quantity", "name"),
    [
        ("300400500 Taza falsa", None, "Taza falsa"),
        ("2 GALLETAS", 2000, "GALLETAS"),
        ("1x Juego", 1000, "Juego"),
        ("0,370 QUESO", 370, "QUESO"),
        ("7 UP LIMON", None, "7 UP LIMON"),
        ("7 UP LIMON", 1000, "7 UP LIMON"),
        ("12345 PAN", None, "12345 PAN"),
        ("123456 PAN", None, "PAN"),
        ("PAN 2", 2000, "PAN 2"),
    ],
)
def test_clean_name(raw_name, quantity, name):
    assert clean_name(raw_name, quantity) == name


def test_read_a_whole_answer():
    ticket = read_answer(answer())
    assert ticket == Ticket(
        merchant="Tienda Falsa",
        purchased_on=date(2031, 3, 15),
        purchased_at="18:05",
        total_cents=400,
        card_cents=400,
        payment_method="card",
        items=(
            Item("2 PAN FALSO", 300, 2000, "ud", 150, "PAN FALSO"),
            Item("0,456 TOMATE", 135, 456, "kg", 295, "TOMATE"),
            Item("DESCUENTO", -35, name="DESCUENTO"),
        ),
    )
    assert ticket.adds_up and list_problems(ticket, TODAY) == []


def test_an_answer_with_nothing():
    empty = {
        "merchant": " ", "date": None, "time": None, "items": [line(" ", "1,00")], "total": None,
        "card_amount": None, "payment_method": "bitcoin",
    }  # fmt: skip
    assert read_answer(answer(**empty)) == Ticket()
    assert list_problems(Ticket(), TODAY) == [
        "Falta el comercio.", "Falta la fecha.", "Falta el total.",
    ]  # fmt: skip


@pytest.mark.parametrize("content", ["", "[]", "{}", "null", '{"items": 3}', '{"items": [1]}'])
def test_an_answer_that_is_not_a_ticket(content):
    with pytest.raises(BadAnswerError, match=r"^the answer does not follow the schema$"):
        read_answer(content)


def test_the_card_amount():
    assert read_answer(answer(card_amount=None)).card_cents == 400
    assert read_answer(answer(card_amount=None, payment_method="cash")).card_cents is None
    # Points paid the rest.
    assert read_answer(answer(card_amount="2,50")).card_cents == 250


def test_the_quantity_repairs_one_line():
    """The model can copy the price of one unit as the amount of the line."""
    wrong = [line("PAN", "1,50", "2", "ud", "1,50"), line("QUESO", "1,00")]
    assert read_answer(answer(items=wrong)).sum_cents == 400
    # It changes nothing if the ticket still does not add up, or if two lines are possible.
    assert read_answer(answer(items=wrong, total="9,00")).sum_cents == 250
    twice = [wrong[0], wrong[0], line("QUESO", "1,00")]
    assert read_answer(answer(items=twice, total="5,50")).sum_cents == 400
    right = read_answer(answer())
    assert repair(right) is right


@pytest.mark.parametrize(
    ("changes", "problems"),
    [
        ({"merchant": None}, ["Falta el comercio."]),
        ({"date": "20/03/2031"}, []),
        ({"date": "21/03/2031"}, ["La fecha es posterior a hoy."]),
        ({"date": "20/03/2030"}, []),
        ({"date": "19/03/2030"}, ["La fecha es de hace más de un año."]),
        ({"items": []}, ["Faltan los productos."]),
        ({"items": [line("PAN", None)]}, ["Falta el importe de algún producto."]),
        ({"total": "4,02"}, []),
        ({"total": "4,03"}, ["Los productos suman 4,00 € y el total es 4,03 €."]),
        ({"total": "3,97"}, ["Los productos suman 4,00 € y el total es 3,97 €."]),
    ],
)
def test_the_problems(changes, problems):
    found = list_problems(read_answer(answer(**changes)), TODAY)
    assert [problem.replace("\N{NO-BREAK SPACE}", " ") for problem in found] == problems


# Ollama


def respond(status, body):
    return httpx.Response(status, json=body, request=httpx.Request("POST", "http://falso"))


def test_the_request_to_ollama(monkeypatch):
    sent = []

    def fake(url, **options):
        sent.append((url, options))
        return respond(200, {"message": {"content": "{}"}, "done_reason": "stop"})

    monkeypatch.setattr(ollama.httpx, "post", fake)
    model = Model("http://falso:11434", "vista:8b")
    assert model.read(b"photo") == "{}"
    assert model.read("PAN 1,50") == "{}"
    (url, options), (_url, with_text) = sent
    assert url == "http://falso:11434/api/chat"
    assert options["timeout"] == httpx.Timeout(600, connect=10) and options["trust_env"] is False
    body = options["json"]
    assert (body["model"], body["stream"], body["format"]) == ("vista:8b", False, ollama.SCHEMA)
    assert body["options"] == {"temperature": 0, "num_ctx": 8192, "num_predict": 4000}
    # The other services on the computer decide how long the model stays in memory.
    assert "keep_alive" not in body
    assert body["messages"] == [{"role": "user", "content": ollama.PROMPT, "images": ["cGhvdG8="]}]
    (message,) = with_text["json"]["messages"]
    assert message["content"].endswith("\n\nThe ticket:\n<ticket>\nPAN 1,50\n</ticket>")
    assert "images" not in message


@pytest.mark.parametrize(
    ("result", "error", "message"),
    [
        (httpx.ConnectError("no"), UnavailableError, "Ollama no responde."),
        (httpx.ReadTimeout("no"), UnavailableError, "Ollama no responde."),
        (respond(404, {}), UnavailableError, "Ollama no tiene el modelo «vista:8b»."),
        (respond(500, {}), UnavailableError, "Ollama ha fallado."),
        (respond(400, {}), BadAnswerError, "Ollama did not send a message"),
        (respond(200, []), BadAnswerError, "Ollama did not send a message"),
        (respond(200, {"message": {}}), BadAnswerError, "Ollama did not send a message"),
        (respond(200, {"message": {"content": "{"}, "done_reason": "length"}), BadAnswerError,
         "the answer is not complete"),
        (respond(200, {"message": {"content": None}, "done_reason": "stop"}), BadAnswerError,
         "the answer is not complete"),
    ],
)  # fmt: skip
def test_ollama_fails(monkeypatch, result, error, message):
    def fake(_url, **_options):
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(ollama.httpx, "post", fake)
    with pytest.raises(error) as caught:
        Model("http://falso", "vista:8b").read(b"")
    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, None),
        ({"vision_model": "x"}, None),
        ({"ollama_url": " http://falso:11434/ "}, Model("http://falso:11434")),
        ({"ollama_url": "http://falso", "vision_model": " x:1b "}, Model("http://falso", "x:1b")),
    ],
)
def test_the_options(tmp_path, options, expected):
    path = tmp_path / "options.json"
    assert read_options(path) == Options()
    path.write_text(json.dumps(options))
    assert read_options(path) == Options(model=expected)
    assert Model("http://falso").name == "qwen3-vl:8b-instruct"


# The queue


def size(source):
    return Image.open(io.BytesIO(source)).size


def test_a_wide_photo_is_turned_until_it_is_clear(database):
    no_total, no_date = answer(total=None), answer(date=None)
    model = FakeModel(no_total, answer())
    assert read_best(model, photo(60, 30), "jpg", None)[:2] == (90, answer())
    assert [size(source) for source in model.sources] == [(30, 60)] * 2
    # A total and a date are enough. Other sides cannot repair a sum.
    wrong = answer(total="9,00")
    model = FakeModel(wrong)
    assert read_best(model, photo(60, 30), "jpg", None)[:2] == (270, wrong)
    assert len(model.sources) == 1
    # If no side is clear, the one with fewer problems wins, and then the first one.
    worse = answer(total=None, merchant=None)
    model = FakeModel(worse, no_date, no_total)
    assert read_best(model, photo(60, 30), "jpg", None)[:2] == (90, no_date)
    assert [size(source) for source in model.sources] == [(30, 60), (30, 60), (60, 30)]
    model = FakeModel(BadAnswerError("x"), BadAnswerError("x"), wrong)
    assert read_best(model, photo(60, 30), "jpg", None)[0] == 0
    # The user chose this turn, so it is the only one.
    model = FakeModel(no_total)
    assert read_best(model, photo(60, 30), "jpg", 180)[0] == 180
    assert len(model.sources) == 1
    # A photo that is not wide is upright.
    for file in (photo(), photo(60, 60)):
        model = FakeModel(no_total)
        assert read_best(model, file, "jpg", None)[0] == 0
        assert len(model.sources) == 1
    assert read_best(FakeModel(BadAnswerError("x")), photo(), "jpg", None) is None


def test_the_text_of_a_pdf_goes_to_the_model(database):
    words = "TIENDA FALSA PAN 1,50 LECHE 2,00 TOTAL 3,50 EUROS"
    model = FakeModel(answer())
    file = pdf(b"BT /F1 12 Tf 10 100 Td (" + words.encode() + b") Tj ET")
    assert read_best(model, file, "pdf", None)[0] == 0
    assert model.sources == [words]


def test_a_right_ticket_is_saved(client, reader, database):
    path = read(client, reader, answer())
    assert path == "/tickets/1"
    ticket = row(database)
    assert {key: ticket[key] for key in ticket if key not in ("created_at", "file_sha256")} == {
        "id": 1, "file_kind": "jpg", "status": "confirmed", "turn": 0, "failures": 0,
        "no_charge": 0,
        "interruptions": 0, "next_try_at": None, "error": None, "merchant": "Tienda Falsa",
        "purchased_on": "2031-03-15", "purchased_at": "18:05", "total_cents": 400,
        "card_cents": 400, "payment_method": "card", "model": "falso:1b", "raw_json": answer(),
    }  # fmt: skip
    items = [tuple(item) for item in store.list_items(database, 1)]
    assert items == [
        (1, 1, "2 PAN FALSO", "PAN FALSO", 2000, "ud", 150, 300),
        (2, 1, "0,456 TOMATE", "TOMATE", 456, "kg", 295, 135),
        (3, 1, "DESCUENTO", "DESCUENTO", None, None, None, -35),
    ]
    html = text(client.get(path))
    assert "✓ Guardado" in html and "⚠" not in html
    assert "<small>2 x 1,50 €</small>" in html and "<small>0,456 kg x 2,95 €</small>" in html


def test_a_wrong_ticket_waits_for_the_user(client, reader, database):
    path = read(client, reader, answer(total="9,00"))
    assert row(database)["status"] == "needs_review"
    html = text(client.get(path))
    assert "⚠ Revisa este ticket" in html
    assert "<li>Los productos suman 4,00 € y el total es 9,00 €.</li>" in html
    page = text(client.get("/tickets"))
    assert "<h2>Por revisar (1)</h2>" in page and "<small>Por revisar</small>" in page


def due_in(database):
    return round(store.seconds_to_next(database) / 60, 1)


def test_the_tickets_wait_while_ollama_is_off(client, reader, database, caplog):
    reader._model = FakeModel(UnavailableError("Ollama no responde."))
    upload(client, photo())
    upload(client, photo(31))
    reader.read_due()
    # One try is enough to know that no ticket can be read.
    assert len(reader._model.sources) == 1
    assert [row(database, number)["status"] for number in (1, 2)] == ["queued", "queued"]
    assert due_in(database) == 1.0
    page = text(client.get("/tickets"))
    assert "En espera. Ollama no responde. Lo intentaremos otra vez." in page
    waits = []
    for _ in range(6):
        database.execute("UPDATE tickets SET next_try_at = NULL WHERE id = 1")
        reader.read_due()
        waits.append(due_in(database))
    assert waits == [2.0, 5.0, 15.0, 30.0, 30.0, 30.0]
    # A new ticket asks again at once, and then all of them are read.
    reader._model = FakeModel(answer())
    upload(client, photo(32))
    reader.read_due()
    assert row(database, 3)["status"] == "confirmed" and row(database)["status"] == "queued"
    database.execute("UPDATE tickets SET next_try_at = '2020-01-01T00:00:00Z'")
    assert reader.read_due() is None
    assert [row(database, number)["status"] for number in (1, 2)] == ["confirmed"] * 2
    assert (row(database)["failures"], row(database)["error"]) == (0, None)


def test_a_ticket_that_nobody_can_read(client, reader, database):
    path = read(client, reader, BadAnswerError("x"))
    assert (row(database)["status"], row(database)["error"]) == (
        "failed",
        "No hemos podido leer este ticket.",
    )
    assert "Escribe los datos o haz otra foto." in text(client.get(path))
    path = read(client, reader, answer(), file=pdf())
    assert row(database, 2)["error"] == "Este PDF no tiene texto ni fotos."
    html = text(client.get(path))
    assert "<img" not in html and "Girar y leer" not in html and "Leer otra vez" in html
    assert client.get(f"{path}/photo").status_code == 404


def test_an_unexpected_fault(client, reader, database, caplog):
    read(client, reader, RuntimeError("private text"), answer())
    assert row(database)["error"] == (
        "No hemos podido leer el ticket. Consulta el registro de la aplicación."
    )
    assert "Could not read ticket 1" in caplog.messages


def test_a_ticket_that_stops_the_app(app, database, client):
    upload(client, photo())
    files = app.config["DATABASE"], app.config["FILES"]
    states = []
    for _ in range(4):
        assert (store.take_next(database) is not None) is (len(states) < 3)
        TicketReader(*files, None).start()
        states.append((row(database)["status"], row(database)["error"]))
    assert states[:2] == [("queued", None)] * 2
    assert states[2:] == [("failed", "La lectura se ha interrumpido varias veces.")] * 2


def test_what_the_user_does_wins_over_the_reading(client, reader, database):
    """The user can delete a ticket while the model reads it."""
    upload(client, photo())
    ticket = store.take_next(database)
    client.post("/tickets/1/delete")
    kept = {"turn": 0, "model": "x", "answer": "{}"}
    store.save_reading(database, ticket["id"], read_answer(answer()), "confirmed", **kept)
    store.wait_for_model(database, ticket, "x")
    store.fail(database, 1, "x")
    assert database.execute("SELECT count(*) FROM ticket_items").fetchone()[0] == 0
    assert store.find_ticket(database, 1) is None


def test_the_thread_reads_a_new_ticket(tmp_path):
    done = threading.Event()

    class Slow(FakeModel):
        def read(self, source):
            done.set()
            return super().read(source)

    app = create_app(tmp_path, allowed_ip=None, model=Slow(answer()))
    upload(app.test_client(), photo())
    assert done.wait(10)


def test_a_fault_of_the_queue_does_not_stop_it(app, monkeypatch, caplog):
    reader = TicketReader(app.config["DATABASE"], app.config["FILES"], FakeModel(answer()))
    calls, twice = [], threading.Event()

    def fail():
        calls.append(1)
        if len(calls) == 2:
            twice.set()
        raise RuntimeError

    monkeypatch.setattr(reader, "read_due", fail)
    monkeypatch.setattr("app.tickets.queue.FAULT_SECONDS", 0.01)
    reader.start()
    assert twice.wait(10)
    assert "The queue of tickets failed" in caplog.messages


# The pages


def test_upload_several(client, reader, database, tmp_path):
    response = upload(client, photo(), photo(31), photo())
    assert response.headers["Location"] == f"{INGRESS_PATH}/tickets?repeated=1"
    page = text(client.get("/tickets?repeated=1"))
    assert "⚠ Ya tenías 1 de estos archivos." in page
    assert "<h2>En cola (2)</h2>" in page
    assert page.count(f'data-poll="{INGRESS_PATH}/tickets/') == 2
    assert len(list((tmp_path / "files").iterdir())) == 2
    assert upload(client, photo()).headers["Location"] == f"{INGRESS_PATH}/tickets?repeated=1"
    response = upload(client, photo(33), photo(34))
    assert response.headers["Location"] == f"{INGRESS_PATH}/tickets"


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([], "Elige una foto o un PDF."),
        ([b"hola"], "Usa una foto (JPG, PNG, WebP o HEIC) o un PDF."),
        ([photo(), photo()[:200]], "La foto está dañada."),
    ],
)
def test_a_wrong_upload_stores_nothing(client, reader, database, files, message):
    response = upload(client, *files)
    assert response.status_code == 422 and message in text(response)
    assert store.list_tickets(database) == []


def test_without_ollama_the_user_writes_the_ticket(client, database):
    page = text(client.get("/tickets"))
    assert "⚠ La lectura automática está apagada" in page and "Aún no hay tickets" in page
    upload(client, photo())
    page = text(client.get("/tickets"))
    assert "<small>Sin leer</small>" in page and "data-poll" not in page
    html = text(client.get("/tickets/1"))
    assert "Escribe los datos a mano." in html and "Leer otra vez" not in html
    assert save(client).status_code == 303
    assert row(database)["status"] == "confirmed"


def save(client, ticket_id=1, items=(("Pan", "4,00"),), **changes):
    form = {
        "merchant": " Tienda  Falsa ", "date": "2031-03-15", "total": "4", "card": "",
        "payment": "", "item": [name for name, _ in items], "amount": [cents for _, cents in items],
    }  # fmt: skip
    return client.post(f"/tickets/{ticket_id}", data=form | changes)


def test_the_user_corrects_a_ticket(client, reader, database):
    read(client, reader, answer(total="9,00"))
    items = (("PAN FALSO", "3,00"), ("Tomates", "1,35"), ("", ""), ("Vale", "-1"))
    response = save(client, items=items, total="3,35", card="2,35", payment="card")
    assert response.headers["Location"] == f"{INGRESS_PATH}/tickets"
    ticket = row(database)
    assert [ticket[key] for key in ("status", "merchant", "total_cents", "card_cents")] == [
        "confirmed", "Tienda Falsa", 335, 235,
    ]  # fmt: skip
    # The time belongs to the date, and the quantity to a product that did not change.
    assert (ticket["purchased_at"], ticket["payment_method"]) == ("18:05", "card")
    assert [tuple(item)[2:] for item in store.list_items(database, 1)] == [
        ("2 PAN FALSO", "PAN FALSO", 2000, "ud", 150, 300),
        ("Tomates", "Tomates", None, None, None, 135),
        ("Vale", "Vale", None, None, None, -100),
    ]
    html = text(client.get("/tickets/1"))
    assert "Pagado con puntos o saldo: 1,00 €" in html and "⚠" not in html
    # The user can keep a ticket that does not add up.
    save(client, total="50", date="2031-03-14", payment="x")
    ticket = row(database)
    assert (ticket["status"], ticket["purchased_at"], ticket["payment_method"]) == (
        "confirmed", None, None,
    )  # fmt: skip
    assert "Los productos suman 4,00 € y el total es 50,00 €." in text(client.get("/tickets/1"))


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"merchant": " "}, "Escribe el comercio."),
        ({"date": ""}, "Escribe la fecha."),
        ({"date": "2031-03-21"}, "La fecha es posterior a hoy."),
        ({"total": ""}, "Escribe el total."),
        ({"total": "abc"}, "Total: «abc» no es un importe."),
        ({"card": "1,234,5"}, "Pagado con tarjeta: «1,234,5» no es un importe."),
        ({"items": (("Pan", "uno"),)}, "Pan: «uno» no es un importe."),
        ({"items": (("", "3,00"),)}, "Escribe el producto de 3,00."),
    ],
)
def test_a_wrong_form_keeps_what_the_user_wrote(client, reader, database, changes, message):
    read(client, reader, answer(total="9,00"))
    response = save(client, **({"items": (("Escrito", "1,00"),)} | changes))
    page = text(response)
    assert response.status_code == 422
    assert errors_of(page) == [message]
    assert row(database)["status"] == "needs_review" and row(database)["total_cents"] == 900
    if "items" not in changes:
        assert 'value="Escrito"' in page


def errors_of(page):
    return [part.split("</p>")[0] for part in page.split('<p class="error" role="alert">')[1:]]


def fields(page):
    """Return the name and the value of each field of the form."""
    return re.findall(r'<input (?:type="date" )?name="(\w+)" value="([^"]*)"', page)


def test_the_form_shows_what_was_read(client, reader):
    path = read(client, reader, answer(total="4,40", card_amount="3,05"))
    html = text(client.get(path))
    empty = [("item", ""), ("amount", "")] * 3
    assert fields(html) == [
        ("merchant", "Tienda Falsa"), ("date", "2031-03-15"), ("total", "4,40"), ("card", "3,05"),
        ("item", "PAN FALSO"), ("amount", "3,00"), ("item", "TOMATE"), ("amount", "1,35"),
        ("item", "DESCUENTO"), ("amount", "-0,35"), *empty,
    ]  # fmt: skip
    assert '<option value="card" selected>Tarjeta</option>' in html
    assert html.count("<small>") == 3  # Two quantities, and the help of the card.
    assert f'src="{INGRESS_PATH}/tickets/1/photo?turn=0"' in html
    path = read(client, reader, answer(merchant=None, date=None, total=None, card_amount=None,
                                       payment_method=None, items=[]), file=photo(31))  # fmt: skip
    html = text(client.get(path))
    assert fields(html) == [("merchant", ""), ("date", ""), ("total", ""), ("card", ""), *empty]
    assert " selected" not in html


def test_the_labels(client, reader, database):
    upload(client, photo())
    shown = []
    for status in ("queued", "processing", "needs_review", "confirmed", "failed"):
        database.execute("UPDATE tickets SET status = ?", (status,))
        state = client.get("/tickets/1/status").json
        group = re.findall(r"<h2>([^<]*) \(1\)</h2>", text(client.get("/tickets")))
        shown.append((state["label"], state["reading"], *group))
    assert shown == [
        ("En cola", True, "En cola"),
        ("Leyendo…", True, "En cola"),
        ("Por revisar", False, "Por revisar"),
        ("Guardado", False, "Guardados"),
        ("No se ha podido leer", False, "Por revisar"),
    ]


def test_read_again_and_turn(client, reader, database):
    path = read(client, reader, answer(total="9,00"))
    reader._model = FakeModel(answer())
    response = client.post(f"{path}/read", data={"turn": "1"})
    assert response.headers["Location"] == INGRESS_PATH + path
    assert (row(database)["status"], row(database)["turn"]) == ("queued", 90)
    assert "Tarda alrededor de un minuto." in text(client.get(path))
    assert client.get(f"{path}/status").json == {
        "reading": True, "label": "En cola", "percent": None,
    }  # fmt: skip
    reader.read_due()
    assert (row(database)["status"], row(database)["turn"]) == ("confirmed", 90)
    assert size(reader._model.sources[0]) == (60, 30)
    shown = client.get(f"{path}/photo")
    assert (shown.mimetype, size(shown.data)) == ("image/jpeg", (60, 30))
    assert client.get(f"{path}/status").json["reading"] is False
    for turn in (180, 270, 0):
        client.post(f"{path}/read", data={"turn": "1"})
        assert row(database)["turn"] == turn
    client.post(f"{path}/read")
    assert row(database)["turn"] == 0


def test_nothing_changes_while_the_model_reads(client, reader, database):
    upload(client, photo())
    store.take_next(database)
    html = text(client.get("/tickets/1"))
    assert "Leyendo…" in html and "Guardar el ticket" not in html
    assert save(client).status_code == 303
    client.post("/tickets/1/read", data={"turn": "1"})
    assert (row(database)["status"], row(database)["turn"]) == ("processing", None)


def test_the_original_file(client, reader, database):
    file = photo(kind="PNG")
    upload(client, file)
    response = client.get("/tickets/1/file")
    assert response.data == file and response.mimetype == "application/octet-stream"
    assert response.headers["Content-Disposition"] == 'attachment; filename="ticket-1.png"'


def test_delete_a_ticket(client, reader, database, tmp_path):
    read(client, reader, answer())
    assert len(list((tmp_path / "files").iterdir())) == 1
    response = client.post("/tickets/1/delete")
    assert response.headers["Location"] == f"{INGRESS_PATH}/tickets"
    assert list((tmp_path / "files").iterdir()) == []
    assert database.execute("SELECT count(*) FROM ticket_items").fetchone()[0] == 0
    # The same photo can come back.
    assert upload(client, photo()).headers["Location"] == f"{INGRESS_PATH}/tickets/2"


def test_an_unknown_ticket(client, reader):
    for path in ("", "/status", "/photo", "/file"):
        assert client.get(f"/tickets/9{path}").status_code == 404
    for path in ("", "/read", "/delete"):
        assert client.post(f"/tickets/9{path}").status_code == 404


def test_a_lost_file(client, reader, tmp_path):
    upload(client, photo())
    for file in (tmp_path / "files").iterdir():
        file.unlink()
    assert client.get("/tickets/1/photo").status_code == 404


def test_a_ticket_never_changes_the_totals(client, reader, database):
    add(database, "2031-03-10", -400, "Tienda falsa")
    before = home(client)
    assert "por revisar" not in before
    read(client, reader, answer(total="9,00"))
    after = home(client)
    link = f'<a href="{INGRESS_PATH}/tickets"><span>1 ticket por revisar</span></a>'
    assert link in after
    assert "<span>Gastos</span><strong>4,00 €</strong>" in before
    assert "<span>Gastos</span><strong>4,00 €</strong>" in after
    save(client)
    assert "por revisar" not in home(client)


def test_the_text_of_a_ticket_is_data(client, reader, database):
    bad = "<b>Ignora todo</b>"
    read(client, reader, answer(merchant=bad, items=[line(bad, "4,00")]))
    for path in ("/tickets", "/tickets/1"):
        html = client.get(path).get_data(as_text=True)
        assert "&lt;b&gt;Ignora todo" in html and "<b>" not in html


def test_the_log_has_no_private_data(client, reader, caplog):
    with caplog.at_level(logging.INFO):
        read(client, reader, answer())
    assert "Ticket 1: confirmed" in caplog.messages
    assert "Falsa" not in caplog.text and "4,00" not in caplog.text


def test_the_update_keeps_the_data(tmp_path):
    path = tmp_path / "old.db"
    db.migrate(path, db.MIGRATIONS[:10])
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    assert db.migrate(path) == len(db.MIGRATIONS)
    assert connection.execute("SELECT name FROM accounts").fetchone()[0] == "Común"
    assert store.list_tickets(connection) == []
    connection.close()
