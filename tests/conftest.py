from functools import cache
from pathlib import Path
from typing import ClassVar

import pytest
from flask import Flask
from jinja2 import BytecodeCache
from werkzeug.routing import Rule

from app import db
from app.import_reader import ImportReader
from app.main import create_app
from app.publisher import SensorPublisher
from app.tickets.queue import TicketReader
from app.version import build_id

INGRESS_PATH = "/api/hassio_ingress/invented-token_123"


class SharedTemplates(BytecodeCache):
    """Compile each template once and not once per test. Jinja checks that the source is equal."""

    compiled: ClassVar[dict[str, bytes]] = {}

    def load_bytecode(self, bucket):
        if bucket.key in self.compiled:
            bucket.bytecode_from_string(self.compiled[bucket.key])

    def dump_bytecode(self, bucket):
        self.compiled[bucket.key] = bucket.bytecode_to_string()


class EmptyDatabase:
    """Run the migrations once and not once per test. Each test gets its own copy."""

    content: ClassVar[bytes] = b""

    @classmethod
    def copy(cls, path):
        if not cls.content:
            new = path.with_suffix(".new")
            db.migrate(new)
            cls.content = new.read_bytes()
            new.unlink()
        path.write_bytes(cls.content)


# This reads all the files of the app. In the mutation test they are large: they hold every break.
known_build_id = cache(build_id)


class SharedRule(Rule):
    """Compile each address once and not once per test."""

    compiled: ClassVar[dict[tuple[str, bool], object]] = {}

    def _compile_builder(self, append_unknown=True):
        key = self.rule, append_unknown
        if key not in self.compiled:
            self.compiled[key] = super()._compile_builder(append_unknown)
        return self.compiled[key]


def new_app(data_dir: Path, **options):
    """Build the app on an empty database, without the work for data that is already there.

    That work is slow, and the mutation test repeats each test that does it. A test of the start of
    the app calls create_app.
    """
    data_dir.mkdir(exist_ok=True)
    EmptyDatabase.copy(data_dir / "finance.db")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Flask, "url_rule_class", SharedRule)
        patch.setattr(db, "migrate", lambda path: None)
        patch.setattr("app.main.build_id", known_build_id)
        patch.setattr("app.main.classify_stored", lambda path: None)
        patch.setattr(ImportReader, "wake", lambda self: None)
        patch.setattr(TicketReader, "start", lambda self: None)
        patch.setattr(SensorPublisher, "start", lambda self: None)
        app = create_app(data_dir, **options)
    app.jinja_env.bytecode_cache = SharedTemplates()
    return app


@pytest.fixture
def app(tmp_path):
    return new_app(tmp_path)


@pytest.fixture
def client(app):
    """A client that looks like Home Assistant ingress."""
    client = app.test_client()
    client.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    client.environ_base["HTTP_X_INGRESS_PATH"] = INGRESS_PATH
    return client
