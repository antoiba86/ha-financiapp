from typing import ClassVar

import pytest
from jinja2 import BytecodeCache

from app.main import create_app

INGRESS_PATH = "/api/hassio_ingress/invented-token_123"


class SharedTemplates(BytecodeCache):
    """Compile each template once and not once per test. Jinja checks that the source is equal."""

    compiled: ClassVar[dict[str, bytes]] = {}

    def load_bytecode(self, bucket):
        if bucket.key in self.compiled:
            bucket.bytecode_from_string(self.compiled[bucket.key])

    def dump_bytecode(self, bucket):
        self.compiled[bucket.key] = bucket.bytecode_to_string()


@pytest.fixture
def app(tmp_path):
    app = create_app(tmp_path)
    app.jinja_env.bytecode_cache = SharedTemplates()
    return app


@pytest.fixture
def client(app):
    """A client that looks like Home Assistant ingress."""
    client = app.test_client()
    client.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    client.environ_base["HTTP_X_INGRESS_PATH"] = INGRESS_PATH
    return client
