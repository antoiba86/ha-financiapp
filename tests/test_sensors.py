import json
import logging
import threading
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
from paho.mqtt.enums import CallbackAPIVersion

from app import db, publisher
from app.main import create_app
from app.options import Options, read_options
from app.publisher import Broker, BrokerError, SensorPublisher, find_broker, send
from app.sensors import (
    Message,
    Updates,
    describe_sensors,
    forget_sensors,
    plain_amount,
    read_known,
    read_state,
    withdraw_messages,
)

# A Wednesday.
TODAY = date(2031, 3, 12)
BROKER = Broker("invented-broker", 1883, "invented-user", "invented-password")


@pytest.fixture
def path(app, tmp_path, monkeypatch):
    monkeypatch.setattr("app.dates.today", lambda: TODAY)
    return tmp_path / "finance.db"


@pytest.fixture
def database(path):
    connection = db.connect(path)
    connection.execute("INSERT INTO accounts (name, bank) VALUES ('Común', 'Banco')")
    yield connection
    connection.close()


def add(connection, day, cents, category=None, kind="normal"):
    connection.execute(
        "INSERT INTO transactions (account_id, booked_on, amount_cents, raw_description, merchant, "
        "category_id, type) VALUES (1, ?, ?, 'Tienda Secreta', 'Tienda Secreta', "
        "(SELECT id FROM categories WHERE name = ?), ?)",
        (day, cents, category, kind),
    )


def key_of(connection, name):
    return str(
        connection.execute("SELECT id FROM categories WHERE name = ?", (name,)).fetchone()[0]
    )


@pytest.mark.parametrize(
    ("cents", "text"),
    [(0, "0.00"), (5, "0.05"), (-5, "-0.05"), (123456, "1234.56"), (-1050, "-10.50")],
)
def test_plain_amount(cents, text):
    assert plain_amount(cents) == text


def test_the_state_without_data(database):
    state = read_state(database, TODAY)
    assert date.fromisoformat(state["month_start"][:10]) == date(2031, 3, 1)
    assert state["month_start"][10:19] == "T00:00:00"
    assert state["month_start"][19:]  # Home Assistant needs the time zone.
    assert (state["spending"], state["budget_left"], state["budget"]) == ("0.00", None, {})
    assert state["to_review"] == 0
    assert state["last_week"]["attributes"]["message"] == (
        "Semana del 3 al 9 de marzo\n"
        "Gastos: 0,00\xa0€ (lo mismo que la semana anterior)\n"
        "Gastos del mes: 0,00\xa0€\n"
        "⚠ Aún no hay movimientos del banco"
    )


def test_the_state_of_the_month(database):
    add(database, "2031-02-28", -9900, "Ocio")
    add(database, "2031-03-01", -2000, "Ocio")
    add(database, "2031-03-31", -1000)
    add(database, "2031-03-05", -3000, kind="cash")
    add(database, "2031-03-05", -7000, "Ocio", "transfer")
    add(database, "2031-03-06", 50000, "Ingresos")
    database.execute("UPDATE categories SET monthly_budget_cents = 1500 WHERE name = 'Ocio'")
    database.execute("UPDATE categories SET monthly_budget_cents = 10000 WHERE name = 'Salud'")
    state = read_state(database, TODAY)
    assert state["spending"] == "60.00"
    assert state["budget_left"] == "95.00"
    assert state["budget"] == {"budget": "115.00", "budget_left": "95.00", "budget_used": 17}
    categories = state["categories"]
    assert categories[key_of(database, "Ocio")] == {
        "amount": "20.00",
        "budget": {"budget": "15.00", "budget_left": "-5.00", "budget_used": 133},
    }
    assert categories["cash"] == {"amount": "30.00", "budget": {}}
    assert categories["none"] == {"amount": "10.00", "budget": {}}
    assert key_of(database, "Ingresos") not in categories


def test_the_month_starts_on_payday(database):
    database.execute("INSERT INTO settings VALUES ('month_start', '10')")
    add(database, "2031-03-09", -100)
    add(database, "2031-03-10", -200)
    add(database, "2031-04-09", -400)
    add(database, "2031-04-10", -800)
    state = read_state(database, TODAY)
    assert state["month_start"].startswith("2031-03-10T00:00:00")
    assert state["spending"] == "6.00"


@pytest.mark.parametrize("today", [date(2031, 3, 10), TODAY, date(2031, 3, 16)])
def test_the_last_week_ends_on_sunday(database, today):
    for day, cents in (
        ("2031-02-23", -1), ("2031-02-24", -200), ("2031-03-02", -300),
        ("2031-03-03", -4000), ("2031-03-09", -5000), ("2031-03-10", -7),
    ):  # fmt: skip
        add(database, day, cents)
    week = read_state(database, today)["last_week"]
    assert week == {
        "amount": "90.00",
        "attributes": {
            "previous": "5.00",
            "first_day": "2031-03-03",
            "last_day": "2031-03-09",
            "message": "Semana del 3 al 9 de marzo\n"
            "Gastos: 90,00\xa0€ (85,00\xa0€ más que la semana anterior)\n"
            "Gastos del mes: 93,07\xa0€",
        },
    }


def add_ticket(connection, name, status="needs_review"):
    connection.execute(
        "INSERT INTO tickets (file_sha256, file_kind, status) VALUES (?, 'jpg', ?)",
        (name, status),
    )


def test_the_message_says_what_needs_attention(database, monkeypatch):
    add(database, "2031-02-25", -1000, "Ocio")
    add(database, "2031-03-08", -400, "Ocio")
    database.execute("UPDATE categories SET monthly_budget_cents = 1500 WHERE name = 'Ocio'")
    add_ticket(database, "a")
    lines = read_state(database, TODAY)["last_week"]["attributes"]["message"].split("\n")
    assert lines[1:] == [
        "Gastos: 4,00\xa0€ (6,00\xa0€ menos que la semana anterior)",
        "Gastos del mes: 4,00\xa0€",
        "Presupuesto libre: 11,00\xa0€",
        "Por revisar: 1 ticket",
        "⚠ Solo hay movimientos del banco hasta el 08/03/2031",
    ]
    states = {1: "ask", 2: "late", 3: "linked", 4: "waiting", 5: "none"}
    monkeypatch.setattr(
        "app.sensors.read_states",
        lambda _: {key: SimpleNamespace(name=name) for key, name in states.items()},
    )
    state = read_state(database, TODAY)
    assert state["to_review"] == 3
    assert "Por revisar: 3 tickets" in state["last_week"]["attributes"]["message"]


def test_an_extract_until_sunday_is_complete(database):
    add(database, "2031-03-09", -400)
    assert "⚠" not in read_state(database, TODAY)["last_week"]["attributes"]["message"]


def test_describe_sensors():
    sensors = describe_sensors([("7", "Niños y más"), ("8", "!!")])
    money = {
        "p": "sensor",
        "device_class": "monetary",
        "unit_of_measurement": "EUR",
        "suggested_display_precision": 2,
    }
    monthly = money | {
        "state_class": "total",
        "last_reset_value_template": "{{ value_json.month_start }}",
    }

    def attributes(value):
        return {
            "json_attributes_topic": "home_finance/state",
            "json_attributes_template": "{{ value_json." + value + " | tojson }}",
        }

    assert sensors == {
        "spending": monthly
        | {
            "name": "Gastos del mes",
            "unique_id": "home_finance_spending",
            "default_entity_id": "sensor.home_finance_spending",
            "value_template": "{{ value_json.spending }}",
        },
        "budget_left": money
        | {
            "name": "Presupuesto libre",
            "unique_id": "home_finance_budget_left",
            "default_entity_id": "sensor.home_finance_budget_left",
            "value_template": "{{ value_json.budget_left }}",
        }
        | attributes("budget"),
        "last_week": money
        | {
            "name": "Gastos de la semana pasada",
            "unique_id": "home_finance_last_week",
            "default_entity_id": "sensor.home_finance_last_week",
            "value_template": "{{ value_json.last_week.amount }}",
        }
        | attributes("last_week.attributes"),
        "to_review": {
            "p": "sensor",
            "icon": "mdi:receipt-text-clock",
            "name": "Tickets por revisar",
            "unique_id": "home_finance_to_review",
            "default_entity_id": "sensor.home_finance_to_review",
            "value_template": "{{ value_json.to_review }}",
        },
        "category_7": monthly
        | {
            "name": "Gastos: Niños y más",
            "unique_id": "home_finance_category_7",
            "default_entity_id": "sensor.home_finance_category_ninos_y_mas",
            "value_template": "{{ value_json.categories['7'].amount }}",
        }
        | attributes("categories['7'].budget"),
        "category_8": monthly
        | {
            "name": "Gastos: !!",
            "unique_id": "home_finance_category_8",
            "default_entity_id": "sensor.home_finance_category_8",
            "value_template": "{{ value_json.categories['8'].amount }}",
        }
        | attributes("categories['8'].budget"),
    }


def test_updates_send_only_what_changes(database, path, monkeypatch):
    reader = db.connect(path)
    updates = Updates(reader, "1.2.3")
    discovery, state = updates.next(announce=False)
    assert (discovery.topic, discovery.retain) == (
        "homeassistant/device/home_finance/config",
        False,
    )
    assert (state.topic, state.retain) == ("home_finance/state", True)
    payload = json.loads(discovery.payload)
    components = payload.pop("cmps")
    assert payload == {
        "dev": {"ids": ["home_finance"], "name": "Finanzas", "sw": "1.2.3"},
        "o": {"name": "Home Finance", "sw": "1.2.3"},
        "state_topic": "home_finance/state",
        "qos": 1,
    }
    assert "Niños" in discovery.payload
    assert read_known(database) == components.keys()
    assert updates.next(announce=False) == []

    add(database, "2031-03-11", -1250, "Ocio")
    (changed,) = updates.next(announce=False)
    assert changed.topic == "home_finance/state"
    assert json.loads(changed.payload)["spending"] == "12.50"
    # Another write that changes no total sends nothing.
    database.execute("UPDATE transactions SET merchant = 'x'")
    assert updates.next(announce=False) == []

    assert updates.next(announce=True) == [discovery, changed]
    monkeypatch.setattr("app.dates.today", lambda: date(2031, 4, 1))
    (april,) = updates.next(announce=False)
    assert json.loads(april.payload)["spending"] == "0.00"
    reader.close()


def test_a_sensor_has_no_shop(database):
    add(database, "2031-03-11", -1250, "Ocio")
    add(database, "2031-03-05", -1250)
    messages = Updates(database, "1").next(announce=False)
    assert len(messages) == 2
    assert all("Secreta" not in message.payload for message in messages)


def test_a_deleted_category_loses_its_sensor(database, path):
    reader = db.connect(path)
    updates = Updates(reader, "1")
    key = f"category_{key_of(database, 'Ocio')}"
    first = json.loads(updates.next(announce=False)[0].payload)["cmps"]
    assert first[key]["name"] == "Gastos: Ocio"
    database.execute("DELETE FROM categories WHERE name = 'Ocio'")
    second = json.loads(updates.next(announce=False)[0].payload)["cmps"]
    assert second[key] == {"p": "sensor"}
    assert second.keys() == first.keys()
    # The app also remembers it after a restart.
    again = json.loads(Updates(reader, "1").next(announce=False)[0].payload)["cmps"]
    assert again == second
    database.execute("INSERT INTO categories (name, kind) VALUES ('Mascotas', 'expense')")
    new = f"category_{key_of(database, 'Mascotas')}"
    assert new in json.loads(updates.next(announce=False)[0].payload)["cmps"]
    assert {key, new} <= read_known(database)
    reader.close()


def test_withdraw_and_forget(database):
    assert withdraw_messages() == [
        Message("homeassistant/device/home_finance/config", "", False),
        Message("home_finance/state", "", True),
    ]
    database.execute("INSERT INTO settings VALUES ('month_start', '5')")
    Updates(database, "1").next(announce=False)
    assert read_known(database)
    forget_sensors(database)
    assert read_known(database) == set()
    assert database.execute("SELECT key FROM settings").fetchall()[0][0] == "month_start"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("{}", False), ('{"sensors": true}', True), ('{"sensors": false}', False),
     ('{"sensors": "yes"}', False)],
)  # fmt: skip
def test_the_option(tmp_path, text, expected):
    path = tmp_path / "options.json"
    path.write_text(text)
    assert read_options(path) == Options(sensors=expected)


# The Supervisor


def answer(monkeypatch, response):
    monkeypatch.setenv("SUPERVISOR_TOKEN", "invented-token")
    calls = []

    def get(url, **options):
        calls.append((url, options))
        if isinstance(response, Exception):
            raise response
        response.request = httpx.Request("GET", url)
        return response

    monkeypatch.setattr(httpx, "get", get)
    return calls


def test_find_the_broker(monkeypatch):
    data = {
        "addon": "core_mosquitto", "host": "invented-broker", "port": "1883", "ssl": False,
        "protocol": "3.1.1", "username": "invented-user", "password": "invented-password",
    }  # fmt: skip
    calls = answer(monkeypatch, httpx.Response(200, json={"result": "ok", "data": data}))
    assert find_broker() == BROKER
    assert calls == [
        (
            "http://supervisor/services/mqtt",
            {
                "headers": {"Authorization": "Bearer invented-token"},
                "timeout": 15,
                "trust_env": False,
            },
        )
    ]
    assert "invented-password" not in repr(BROKER)
    data |= {"username": "", "password": "", "ssl": True}
    answer(monkeypatch, httpx.Response(200, json={"data": data}))
    assert find_broker() == Broker("invented-broker", 1883, None, None, True)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(400, json={"result": "error", "message": "invented"}),
        httpx.Response(200, json={"result": "ok"}),
        httpx.Response(200, json={"data": None}),
        httpx.Response(200, text="not json"),
        httpx.ConnectError("invented"),
    ],
)
def test_no_broker(monkeypatch, response):
    calls = answer(monkeypatch, response)
    with pytest.raises(BrokerError, match=r"^No hay ningún servidor MQTT en Home Assistant$"):
        find_broker()
    assert len(calls) == 1


def test_no_broker_outside_home_assistant(monkeypatch):
    calls = answer(monkeypatch, httpx.Response(500))
    monkeypatch.delenv("SUPERVISOR_TOKEN")
    with pytest.raises(BrokerError, match=r"^No hay ningún servidor MQTT en Home Assistant$"):
        find_broker()
    assert calls == []


# The connection


class FakeClient:
    """A client whose broker answers at once. `steps` run one by one when the app waits."""

    def __init__(self, *values, **options):
        self.made_with = values, options
        self.calls = []
        self.sent = []
        self.refuse = self.silent = self.unreachable = False
        self.delivers = True

    def __call__(self, *values, **options):
        self.made_with = values, options
        return self

    def username_pw_set(self, *values):
        self.calls.append(("login", *values))

    def tls_set(self):
        self.calls.append(("tls",))

    def connect(self, *values):
        self.calls.append(("connect", *values))
        if self.unreachable:
            raise ConnectionRefusedError

    def loop_start(self):
        self.calls.append(("start",))
        if not self.silent:
            self.on_connect(self, None, None, SimpleNamespace(is_failure=self.refuse), None)

    def subscribe(self, topic, qos):
        self.calls.append(("subscribe", topic, qos))

    def publish(self, topic, payload, qos, retain):
        assert qos == 1
        self.sent.append(Message(topic, payload, retain))
        return SimpleNamespace(
            wait_for_publish=lambda timeout: None, is_published=lambda: self.delivers
        )

    def disconnect(self):
        self.calls.append(("disconnect",))

    def loop_stop(self):
        self.calls.append(("stop",))


@pytest.fixture
def broker(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(publisher, "Client", client)
    monkeypatch.setattr(publisher, "ANSWER_SECONDS", 0.01)
    return client


class Steps(threading.Event):
    """Run a step each time that the app waits for news, and check the wait."""

    def __init__(self, steps):
        super().__init__()
        self.steps = steps

    def wait(self, timeout=None):
        if timeout == publisher.CHECK_SECONDS:
            self.steps.pop(0)()
            return True
        return super().wait(timeout)


def make(path, is_on=True, steps=(), find=lambda: BROKER):
    sensors = SensorPublisher(path, is_on, find)
    sensors._event = Steps(list(steps))
    return sensors


def test_send_until_the_connection_ends(path, database, broker, caplog):
    caplog.set_level(logging.INFO)
    seen = []

    def note():
        seen.append((sensors.status, [message.topic for message in broker.sent]))
        broker.sent.clear()

    def spend():
        note()
        add(database, "2031-03-11", -100)

    def restart_home_assistant():
        note()
        broker.on_message(broker, None, SimpleNamespace(payload=b"online"))

    def stop_home_assistant():
        note()
        broker.on_message(broker, None, SimpleNamespace(payload=b"offline"))

    def end():
        note()
        broker.on_disconnect(broker, None, None, None, None)

    sensors = make(path, steps=[spend, restart_home_assistant, stop_home_assistant, end])
    assert sensors.status == "Conectando…"
    assert sensors._try() is False
    both = ["homeassistant/device/home_finance/config", "home_finance/state"]
    assert seen == [
        ("Conectados", both),
        ("Conectados", ["home_finance/state"]),
        ("Conectados", both),
        ("Conectados", []),
    ]
    assert broker.made_with == ((CallbackAPIVersion.VERSION2,), {"reconnect_on_failure": False})
    assert broker.calls == [
        ("login", "invented-user", "invented-password"),
        ("connect", "invented-broker", 1883),
        ("start",),
        ("subscribe", "homeassistant/status", 1),
        ("disconnect",),
        ("stop",),
    ]
    assert sensors.status == "El servidor MQTT no responde"
    assert caplog.messages == ["Sensors: connected", "Sensors: El servidor MQTT no responde"]


def test_a_broker_with_tls(path, broker):
    broker.unreachable = True
    make(path, find=lambda: Broker("invented-broker", 8883, ssl=True))._try()
    assert broker.calls == [
        ("login", None, None), ("tls",), ("connect", "invented-broker", 8883),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("fault", "status"),
    [
        ("unreachable", "El servidor MQTT no responde"),
        ("silent", "El servidor MQTT no responde"),
        ("refuse", "El servidor MQTT rechaza la conexión"),
    ],
)
def test_a_broker_that_fails(path, broker, caplog, fault, status):
    setattr(broker, fault, True)
    sensors = make(path)
    for _ in range(2):
        assert sensors._try() is False
        assert sensors.status == status
    # A fault that repeats is in the log once.
    assert caplog.messages == [f"Sensors: {status}"]
    assert broker.sent == []


def test_a_refused_connection_keeps_its_reason(path, broker):
    broker.refuse = True
    start = broker.loop_start

    def refuse_and_end():
        start()
        broker.on_disconnect(broker, None, None, None, None)

    broker.loop_start = refuse_and_end
    sensors = make(path)
    sensors._try()
    assert sensors.status == "El servidor MQTT rechaza la conexión"


def test_an_unexpected_fault_does_not_end_the_work(path, broker, caplog):
    def fail():
        raise RuntimeError("invented")

    sensors = make(path, find=fail)
    assert sensors._try() is False
    assert sensors.status == "Ha fallado el envío. Consulta el registro de la aplicación"
    assert caplog.messages == ["The sensors failed"]


def test_a_message_that_does_not_arrive(broker):
    broker.delivers = False
    with pytest.raises(BrokerError, match=r"^El servidor MQTT no responde$"):
        send(broker, [Message("a", "b", True)])

    def fail(timeout):
        raise RuntimeError

    broker.publish = lambda *_values, **_options: SimpleNamespace(wait_for_publish=fail)
    with pytest.raises(BrokerError, match=r"^El servidor MQTT no responde$"):
        send(broker, [Message("a", "b", True)])


def test_turning_the_sensors_off_removes_them(path, database, broker, caplog):
    caplog.set_level(logging.INFO)
    Updates(database, "1").next(announce=False)
    sensors = make(path, is_on=False)
    broker.unreachable = True
    assert sensors._try() is False
    assert sensors.status == "Apagados"
    assert read_known(database)
    broker.unreachable = False
    assert sensors._try() is True
    assert broker.sent == withdraw_messages()
    assert read_known(database) == set()
    assert sensors.status == "Apagados"
    assert caplog.messages[-1] == "Sensors: removed"


def test_a_refused_removal_is_not_forgotten(path, database, broker):
    Updates(database, "1").next(announce=False)
    broker.refuse = True
    assert make(path, is_on=False)._try() is False
    assert broker.sent == []
    assert read_known(database)


@pytest.mark.parametrize(
    ("is_on", "sent_before", "starts"),
    [(True, False, True), (False, True, True), (False, False, False)],
)
def test_start(path, database, monkeypatch, is_on, sent_before, starts):
    if sent_before:
        Updates(database, "1").next(announce=False)
    ran = threading.Event()
    monkeypatch.setattr(SensorPublisher, "_run", lambda self: ran.set())
    SensorPublisher(path, is_on).start()
    assert ran.wait(5 if starts else 0.05) is starts


def test_try_again_until_it_works(path, monkeypatch):
    results = [False, False, True]
    monkeypatch.setattr(SensorPublisher, "_try", lambda self: results.pop(0))
    waits = []
    monkeypatch.setattr(threading.Event, "wait", lambda self, timeout=None: waits.append(timeout))
    SensorPublisher(path, True)._run()
    assert waits == [60, 60]
    assert results == []


@pytest.mark.parametrize(("is_on", "status"), [(False, "Apagados"), (True, "Conectando…")])
def test_the_page_shows_the_status(tmp_path, monkeypatch, is_on, status):
    started = []
    monkeypatch.setattr(SensorPublisher, "start", lambda self: started.append(self._is_on))
    app = create_app(tmp_path / "data", allowed_ip=None, sensors=is_on)
    assert started == [is_on]
    client = app.test_client()
    for page in (client.get("/diagnostics"), client.post("/diagnostics/upload")):
        assert f"<dt>Sensores</dt><dd>{status}</dd>" in page.text
