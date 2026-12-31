"""A stand-in for Home Assistant ingress: remove the prefix and send it as a header.

It is also a stand-in for Ollama, which answers with an invented ticket.

ci/test-browser.sh runs this text inside a container, so it uses the standard library only.
"""

import http.client
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PREFIX = "/api/hassio_ingress/token"
APP = ("172.30.33.10", 8099)
HOP_BY_HOP = ("connection", "transfer-encoding", "keep-alive", "server", "date")


class Ingress(BaseHTTPRequestHandler):
    def forward(self) -> None:
        # A link that lost the prefix must fail here, as it does in Home Assistant.
        if not self.path.startswith(PREFIX + "/"):
            self.send_error(404, "Outside the ingress prefix")
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
        headers["X-Ingress-Path"] = PREFIX
        connection = http.client.HTTPConnection(*APP, timeout=10)
        connection.request(self.command, self.path.removeprefix(PREFIX), body or None, headers)
        response = connection.getresponse()
        content = response.read()
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in (*HOP_BY_HOP, "content-length"):
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)
        connection.close()

    do_GET = do_POST = forward


TICKET = {
    "merchant": "Supermercado Falso",
    "date": time.strftime("%d/%m/%Y"),
    "time": "10:30",
    "items": [
        {"raw_name": name, "total": total, "quantity": quantity, "unit": unit, "unit_price": price}
        for name, total, quantity, unit, price in (
            ("3 LECHE INFANTIL FALSA", "38,85", "3", "ud", "12,95"),
            ("0,456 TOMATE DE RAMA DE LA HUERTA", "1,35", "0,456", "kg", "2,95"),
            ("PAPEL HIGIÉNICO", "4,20", None, None, None),
            ("DESCUENTO SOCIO", "-2,00", None, None, None),
        )
    ],
    # The sum is 42,40, so the user must review it.
    "total": "44,40",
    "card_amount": "40,00",
    "payment_method": "card",
}


class Ollama(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.path == "/api/chat" and body["messages"][0]["images"]
        time.sleep(1)
        message = {"message": {"content": json.dumps(TICKET)}, "done_reason": "stop"}
        content = json.dumps(message).encode()
        self.send_response(200 if ok else 400)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)


if __name__ == "__main__":
    ollama = ThreadingHTTPServer(("", 11434), Ollama)
    threading.Thread(target=ollama.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("", 8080), Ingress).serve_forever()
