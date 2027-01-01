"""The totals that Home Assistant shows as sensors, and how it finds them with MQTT discovery.

Home Assistant stores the history of a sensor, so there is never a shop or a single transaction.
"""

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import dates
from .budgets import Budget, add_budgets, list_budgets
from .categorise import list_categories
from .importers.columns import normalise
from .matching import read_states
from .money import format_amount
from .periods import format_days
from .reports import spending_by_category
from .settings import month_rule
from .tickets.store import count_to_review
from .transactions import SPECIAL_CATEGORIES, Filters, add_up

DEVICE = "home_finance"
DISCOVERY_TOPIC = f"homeassistant/device/{DEVICE}/config"
STATE_TOPIC = f"{DEVICE}/state"
# Home Assistant says here that it has started, so it needs the sensors again.
BIRTH_TOPIC = "homeassistant/status"
KNOWN = "mqtt_sensors"

Json = dict[str, object]


@dataclass(frozen=True)
class Message:
    """An empty payload removes the last one from the broker."""

    topic: str
    payload: str
    retain: bool


def plain_amount(cents: int) -> str:
    """Return a number for Home Assistant. It is a text, so it is never a float here."""
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100}.{abs(cents) % 100:02}"


def spent(connection: sqlite3.Connection, first: date, last: date) -> int:
    filters = Filters(first=first.isoformat(), last=last.isoformat())
    return -add_up(connection, filters).spending_cents


def list_spending_categories(connection: sqlite3.Connection) -> list[tuple[str, str]]:
    """Return the key and the name of everything that can have spending."""
    own = [
        (str(row["id"]), str(row["name"]))
        for row in list_categories(connection)
        if row["kind"] == "expense"
    ]
    return [*own, *((key, SPECIAL_CATEGORIES[key]) for key in ("cash", "none"))]


def describe_budget(budget: Budget | None) -> Json:
    if budget is None:
        return {}
    return {
        "budget": plain_amount(budget.cents),
        "budget_left": plain_amount(budget.left_cents),
        "budget_used": budget.used,
    }


def read_state(connection: sqlite3.Connection, today: date) -> Json:
    """Return the value of every sensor."""
    rule = month_rule(connection)
    month = rule.month_of(today)
    first, last = rule.first_day(month), rule.last_day(month)
    bars = spending_by_category(connection, Filters(first=first.isoformat(), last=last.isoformat()))
    by_category = {bar.key: bar.cents for bar in bars}
    budgets = list_budgets(connection, by_category)
    total = add_budgets(budgets)
    by_key = {budget.key: budget for budget in budgets}
    to_review = count_to_review(connection) + sum(
        state.name in ("ask", "late") for state in read_states(connection).values()
    )
    month_cents = spent(connection, first, last)
    return {
        "month_start": datetime.combine(first, time()).astimezone().isoformat(),
        "spending": plain_amount(month_cents),
        "budget_left": total and plain_amount(total.left_cents),
        "budget": describe_budget(total),
        "to_review": to_review,
        "last_week": read_last_week(connection, today, month_cents, total, to_review),
        "categories": {
            key: {
                "amount": plain_amount(by_category.get(key, 0)),
                "budget": describe_budget(by_key.get(key)),
            }
            for key, _name in list_spending_categories(connection)
        },
    }


def read_last_week(
    connection: sqlite3.Connection,
    today: date,
    month_cents: int,
    budget: Budget | None,
    to_review: int,
) -> Json:
    """Return the last complete week, from Monday to Sunday, and a text for a message."""
    last = today - timedelta(days=today.weekday() + 1)
    first = last - timedelta(days=6)
    week = timedelta(days=7)
    cents, before = spent(connection, first, last), spent(connection, first - week, last - week)
    latest = connection.execute("SELECT max(booked_on) FROM transactions").fetchone()[0]
    if cents == before:
        difference = "lo mismo que"
    else:
        amount = format_amount(abs(cents - before))
        difference = f"{amount} {'más' if cents > before else 'menos'} que"
    lines = [
        f"Semana {format_days(first, last)}",
        f"Gastos: {format_amount(cents)} ({difference} la semana anterior)",
        f"Gastos del mes: {format_amount(month_cents)}",
    ]
    if budget:
        lines.append(f"Presupuesto libre: {format_amount(budget.left_cents)}")
    if to_review:
        lines.append(f"Por revisar: {to_review} {'ticket' if to_review == 1 else 'tickets'}")
    if latest is None:
        lines.append("⚠ Aún no hay movimientos del banco")
    elif latest < last.isoformat():
        until = dates.format_date(date.fromisoformat(latest))
        lines.append(f"⚠ Solo hay movimientos del banco hasta el {until}")
    return {
        "amount": plain_amount(cents),
        "attributes": {
            "previous": plain_amount(before),
            "first_day": first.isoformat(),
            "last_day": last.isoformat(),
            "message": "\n".join(lines),
        },
    }


def describe_sensors(categories: list[tuple[str, str]]) -> dict[str, Json]:
    """Return the settings of each sensor for Home Assistant."""
    money: Json = {
        "p": "sensor",
        "device_class": "monetary",
        "unit_of_measurement": "EUR",
        "suggested_display_precision": 2,
    }
    # Home Assistant adds up each month on its own, because it knows when the month starts.
    monthly = money | {
        "state_class": "total",
        "last_reset_value_template": "{{ value_json.month_start }}",
    }

    def sensor(kind: Json, key: str, name: str, value: str, attributes: str | None = None) -> Json:
        settings = kind | {
            "name": name,
            "unique_id": f"{DEVICE}_{key}",
            "value_template": f"{{{{ value_json.{value} }}}}",
        }
        if attributes:
            settings |= {
                "json_attributes_topic": STATE_TOPIC,
                "json_attributes_template": f"{{{{ value_json.{attributes} | tojson }}}}",
            }
        return settings

    sensors = {
        "spending": sensor(monthly, "spending", "Gastos del mes", "spending"),
        "budget_left": sensor(money, "budget_left", "Presupuesto libre", "budget_left", "budget"),
        "last_week": sensor(
            money, "last_week", "Gastos de la semana pasada", "last_week.amount",
            "last_week.attributes",
        ),
        "to_review": sensor(
            {"p": "sensor", "icon": "mdi:receipt-text-clock"}, "to_review", "Tickets por revisar",
            "to_review",
        ),
    }  # fmt: skip
    for key, sensor_settings in sensors.items():
        sensor_settings["default_entity_id"] = f"sensor.{DEVICE}_{key}"
    for key, name in categories:
        place = f"categories['{key}']"
        settings = sensor(
            monthly, f"category_{key}", f"Gastos: {name}", f"{place}.amount", f"{place}.budget"
        )
        slug = normalise(name).replace(" ", "_") or key
        settings["default_entity_id"] = f"sensor.{DEVICE}_category_{slug}"
        sensors[f"category_{key}"] = settings
    return sensors


def discovery_message(sensors: dict[str, Json], known: set[str], version: str) -> Message:
    """Announce the sensors. A known one without settings disappears from Home Assistant."""
    removed: dict[str, Json] = {key: {"p": "sensor"} for key in sorted(known - sensors.keys())}
    payload = {
        "dev": {"ids": [DEVICE], "name": "Finanzas", "sw": version},
        "o": {"name": "Home Finance", "sw": version},
        "cmps": removed | sensors,
        "state_topic": STATE_TOPIC,
        "qos": 1,
    }
    # A discovery message that stays in the broker would bring back sensors that are turned off.
    return Message(DISCOVERY_TOPIC, json.dumps(payload, ensure_ascii=False), False)


def read_known(connection: sqlite3.Connection) -> set[str]:
    """Return the keys of all the sensors that Home Assistant has received."""
    row = connection.execute("SELECT value FROM settings WHERE key = ?", (KNOWN,)).fetchone()
    return set(json.loads(row[0])) if row else set()


class Updates:
    """Give the messages that Home Assistant needs, and none when nothing changes."""

    def __init__(self, connection: sqlite3.Connection, version: str) -> None:
        self._connection = connection
        self._version = version
        self._seen: tuple[int, date] | None = None
        self._last: dict[str, Message] = {}

    def next(self, *, announce: bool) -> list[Message]:
        """Return what is new. `announce` gives everything, for a Home Assistant that starts."""
        if announce:
            self._seen, self._last = None, {}
        # SQLite changes this number when another connection writes.
        number = self._connection.execute("PRAGMA data_version").fetchone()[0]
        seen = number, dates.today()
        if seen == self._seen:
            return []
        sensors = describe_sensors(list_spending_categories(self._connection))
        known = read_known(self._connection)
        messages = [
            discovery_message(sensors, known, self._version),
            Message(
                STATE_TOPIC,
                json.dumps(read_state(self._connection, seen[1]), ensure_ascii=False),
                True,
            ),
        ]
        if not sensors.keys() <= known:
            self._connection.execute(
                "INSERT INTO settings VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (KNOWN, json.dumps(sorted(known | sensors.keys()))),
            )
        new = [message for message in messages if self._last.get(message.topic) != message]
        self._last = {message.topic: message for message in messages}
        self._seen = seen
        return new


def withdraw_messages() -> list[Message]:
    """Remove the sensors from Home Assistant and the totals from the broker."""
    return [Message(DISCOVERY_TOPIC, "", False), Message(STATE_TOPIC, "", True)]


def forget_sensors(connection: sqlite3.Connection) -> None:
    connection.execute("DELETE FROM settings WHERE key = ?", (KNOWN,))
