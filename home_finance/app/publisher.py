"""Send the sensors to the MQTT broker of Home Assistant, in the background."""

import logging
import os
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from paho.mqtt.client import Client, MQTTMessage
from paho.mqtt.enums import CallbackAPIVersion

from . import db
from .sensors import BIRTH_TOPIC, Message, Updates, forget_sensors, read_known, withdraw_messages
from .version import app_version

SUPERVISOR_URL = "http://supervisor/services/mqtt"
CHECK_SECONDS = 10
RETRY_SECONDS = 60
ANSWER_SECONDS = 15

OFF = "Apagados"
STARTING = "Conectando…"
CONNECTED = "Conectados"
NO_BROKER = "No hay ningún servidor MQTT en Home Assistant"
NO_ANSWER = "El servidor MQTT no responde"
REFUSED = "El servidor MQTT rechaza la conexión"
UNEXPECTED = "Ha fallado el envío. Consulta el registro de la aplicación"


class BrokerError(Exception):
    """The message says why there is no connection."""


@dataclass(frozen=True)
class Broker:
    host: str
    port: int
    username: str | None = None
    password: str | None = field(default=None, repr=False)
    ssl: bool = False


def find_broker() -> Broker:
    """Ask the Supervisor for the broker. No option needs its password."""
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        raise BrokerError(NO_BROKER)
    try:
        response = httpx.get(
            SUPERVISOR_URL,
            headers={"Authorization": f"Bearer {token}"},
            timeout=ANSWER_SECONDS,
            trust_env=False,
        )
        response.raise_for_status()
        data = response.json()["data"]
        return Broker(
            str(data["host"]),
            int(data["port"]),
            data.get("username") or None,
            data.get("password") or None,
            bool(data.get("ssl")),
        )
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        raise BrokerError(NO_BROKER) from error


class SensorPublisher:
    def __init__(
        self, database: Path, is_on: bool, find: Callable[[], Broker] = find_broker
    ) -> None:
        self._database = database
        self._is_on = is_on
        self._find = find
        self._event = threading.Event()
        self._announce = False
        self._problem: str | None = None
        self._logged: str | None = None
        self.status = STARTING if is_on else OFF

    def start(self) -> None:
        """Send the sensors. If they are off now, remove the ones that were sent before."""
        connection = db.connect(self._database)
        try:
            needed = self._is_on or read_known(connection)
        finally:
            connection.close()
        if needed:
            threading.Thread(target=self._run, name="sensors", daemon=True).start()

    def _run(self) -> None:
        while not self._try():
            threading.Event().wait(RETRY_SECONDS)

    def _try(self) -> bool:
        """Connect and send until the connection ends. Return True when there is no more work."""
        try:
            self._serve()
            return True
        except BrokerError as error:
            problem = str(error)
            # Without a broker this repeats every minute, and the log needs it once.
            if problem != self._logged:
                logging.warning("Sensors: %s", problem)
            self._logged = problem
        except Exception:
            logging.exception("The sensors failed")
            problem = UNEXPECTED
        if self._is_on:
            self.status = problem
        return False

    def _serve(self) -> None:
        broker = self._find()
        self._event.clear()
        self._announce, self._problem = False, None
        client = self._make_client(broker)
        try:
            client.connect(broker.host, broker.port)
        except OSError as error:
            raise BrokerError(NO_ANSWER) from error
        connection = db.connect(self._database)
        client.loop_start()
        try:
            if not self._event.wait(ANSWER_SECONDS):
                raise BrokerError(NO_ANSWER)
            if self._is_on:
                self._send_changes(client, connection)
            else:
                self._check()
                send(client, withdraw_messages())
                forget_sensors(connection)
                logging.info("Sensors: removed")
        finally:
            client.disconnect()
            client.loop_stop()
            connection.close()

    def _send_changes(self, client: Client, connection: sqlite3.Connection) -> None:
        updates = Updates(connection, app_version())
        while True:
            self._event.clear()
            self._check()
            announce, self._announce = self._announce, False
            send(client, updates.next(announce=announce))
            if self.status != CONNECTED:
                logging.info("Sensors: connected")
                self.status, self._logged = CONNECTED, None
            self._event.wait(CHECK_SECONDS)

    def _check(self) -> None:
        if self._problem:
            raise BrokerError(self._problem)

    def _make_client(self, broker: Broker) -> Client:
        client = Client(CallbackAPIVersion.VERSION2, reconnect_on_failure=False)
        client.username_pw_set(broker.username, broker.password)
        if broker.ssl:
            client.tls_set()

        def on_connect(_client: Client, _data: Any, _flags: Any, reason: Any, _more: Any) -> None:
            if reason.is_failure:
                self._problem = REFUSED
            else:
                client.subscribe(BIRTH_TOPIC, qos=1)
                self._announce = True
            self._event.set()

        def on_message(_client: Client, _data: Any, message: MQTTMessage) -> None:
            if message.payload == b"online":
                self._announce = True
                self._event.set()

        def on_disconnect(*_values: Any) -> None:
            self._problem = self._problem or NO_ANSWER
            self._event.set()

        client.on_connect = on_connect
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        return client


def send(client: Client, messages: list[Message]) -> None:
    """Send in order, and wait until the broker has each message."""
    for message in messages:
        sent = client.publish(message.topic, message.payload, qos=1, retain=message.retain)
        try:
            sent.wait_for_publish(ANSWER_SECONDS)
        except (RuntimeError, ValueError) as error:
            raise BrokerError(NO_ANSWER) from error
        if not sent.is_published():
            raise BrokerError(NO_ANSWER)
