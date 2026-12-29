import pytest

from app.main import create_app

INGRESS_PATH = "/api/hassio_ingress/invented-token_123"


@pytest.fixture
def app(tmp_path):
    return create_app(tmp_path)


@pytest.fixture
def client(app):
    """A client that looks like Home Assistant ingress."""
    client = app.test_client()
    client.environ_base["REMOTE_ADDR"] = "172.30.32.2"
    client.environ_base["HTTP_X_INGRESS_PATH"] = INGRESS_PATH
    return client
