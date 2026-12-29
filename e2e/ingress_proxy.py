"""A stand-in for Home Assistant ingress: remove the prefix and send it as a header.

ci/test-browser.sh runs this text inside a container, so it uses the standard library only.
"""

import http.client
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


if __name__ == "__main__":
    ThreadingHTTPServer(("", 8080), Ingress).serve_forever()
