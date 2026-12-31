"""Support for running behind Home Assistant ingress."""

import re
from collections.abc import Iterable
from ipaddress import ip_address, ip_network
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from _typeshed.wsgi import StartResponse, WSGIApplication, WSGIEnvironment

INGRESS_IP = "172.30.32.2"
# Home Assistant and its apps. The home network cannot reach it.
INTERNAL_NETWORK = ip_network("172.30.32.0/23")
_INGRESS_PATH = re.compile(r"/[A-Za-z0-9_\-]+(?:/[A-Za-z0-9_\-]+)*")


def is_internal(address: str | None) -> bool:
    try:
        return ip_address(address or "") in INTERNAL_NETWORK
    except ValueError:
        return False


class IngressPrefix:
    """Make url_for() include the path that Home Assistant serves the app under.

    Ingress removes the prefix from the request path and sends it in X-Ingress-Path.
    """

    def __init__(self, wsgi_app: WSGIApplication) -> None:
        self.wsgi_app = wsgi_app

    def __call__(self, environ: WSGIEnvironment, start_response: StartResponse) -> Iterable[bytes]:
        prefix = environ.get("HTTP_X_INGRESS_PATH", "").rstrip("/")
        environ["SCRIPT_NAME"] = prefix if _INGRESS_PATH.fullmatch(prefix) else ""
        return self.wsgi_app(environ, start_response)
