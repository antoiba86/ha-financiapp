#!/usr/bin/env bash
# Build the image and test it on a network like the one of Home Assistant.
# Usage: ci/test-image.sh [amd64|aarch64]   Default: the architecture of this machine.
set -euo pipefail
cd "$(dirname "$0")/.."

STARTS=10
# shellcheck source=ci/image.sh
source ci/image.sh

# Send a request from a given address. Prints the status, the redirect and the page.
request() {
  docker run --rm -i --platform "$platform" --network "$name" --ip "$1" -e "TOKEN=${4:-}" \
    --entrypoint python3 "$name" - "$2" "${3:-}" <<'PY'
import http.client, os, sys
path, body = sys.argv[1], sys.argv[2]
connection = http.client.HTTPConnection("172.30.33.10", 8099, timeout=10)
headers = {"X-Ingress-Path": "/api/hassio_ingress/token"}
if body:
    headers["Content-Type"] = "application/x-www-form-urlencoded"
if os.environ["TOKEN"]:
    headers["X-Intake-Token"] = os.environ["TOKEN"]
connection.request("POST" if body else "GET", path, body or None, headers)
response = connection.getresponse()
print(response.status, response.getheader("Location", ""))
print(response.read().decode())
PY
}

for _ in $(seq "$STARTS"); do start; done
echo "ok: $STARTS of $STARTS starts"

page="$(request 172.30.32.2 /)"
[[ "$page" == 200* ]] || fail "ingress was refused"
[[ "$page" == *'href="/api/hassio_ingress/token/more"'* ]] || fail "links lost the ingress prefix"
build="$(cd home_finance && PYTHONDONTWRITEBYTECODE=1 python3 -m app.version)"
[[ "$page" == *"$version · $build"* ]] || fail "the image runs other files than $build"
echo "ok: ingress, version $version, build $build"

[[ "$(request 172.30.33.77 /)" == 403* ]] || fail "another address was accepted"
echo "ok: other addresses are refused"

file='{"filename": "invented.csv", "content": "YTtiCjE7Mgo="}'
[[ "$(request 172.30.33.77 /api/intake/extract "$file" "$intake_token")" == 200*'"status":"failed"'* ]] \
  || fail "the intake did not read the file"
[[ "$(request 172.30.33.77 /api/intake/extract "$file" wrong)" == 401* ]] \
  || fail "the intake accepted a wrong token"
[[ "$(request 172.30.33.77 / "" "$intake_token")" == 403* ]] || fail "the token opened another page"
ticket='{"merchant": "Invented", "date": "'"$(date +%F)"'", "total": 2, "items": [{"name": "Bread", "total": "2,00"}]}'
[[ "$(request 172.30.33.77 /api/intake/ticket "$ticket" "$intake_token")" == 200*'"status":"saved"'* ]] \
  || fail "the intake did not save the ticket"
[[ "$(request 172.30.33.77 /api/intake/ticket "$ticket" wrong)" == 401* ]] \
  || fail "the intake of tickets accepted a wrong token"
echo "ok: the intake needs its token"

[[ "$(request 172.30.32.2 /accounts 'name=Invented&bank=Bank')" == "303 /api/hassio_ingress/token/accounts"* ]] \
  || fail "the account was not created"
docker kill "$name" >/dev/null
start
[[ "$(request 172.30.32.2 /accounts)" == *Invented* ]] || fail "data was lost"
echo "ok: data survives a hard stop and a new container"

[[ "$(request 172.30.32.2 /diagnostics)" == *"<dd>Apagados</dd>"* ]] || fail "the sensors are not off"
docker run -d --name "$name-mqtt" --network "$name" --ip 172.30.33.20 --network-alias invented-broker \
  eclipse-mosquitto:2.1.4-alpine mosquitto -c /mosquitto-no-auth.conf >/dev/null
# This stand-in for the Supervisor gives the address of the broker.
docker run -d --name "$name-supervisor" --platform "$platform" --network "$name" --ip 172.30.33.21 \
  --network-alias supervisor --entrypoint python3 "$name" -c '
import http.server, json
class Supervisor(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        ok = (self.path, self.headers["Authorization"]) == ("/services/mqtt", "Bearer invented-token")
        self.send_response(200 if ok else 403)
        self.end_headers()
        data = {"host": "invented-broker", "port": 1883, "ssl": False, "username": "", "password": ""}
        self.wfile.write(json.dumps({"result": "ok", "data": data}).encode())
http.server.HTTPServer(("", 80), Supervisor).serve_forever()' >/dev/null
docker exec "$name" sh -c "echo '{\"sensors\": true}' > /data/options.json"
start
state="$(docker exec "$name-mqtt" mosquitto_sub -t home_finance/state -C 1 -W 90)" \
  || fail "the sensors did not reach the broker"
[[ "$state" == *'"spending": "'* ]] || fail "the sensors have no spending"
for _ in $(seq 20); do
  page="$(request 172.30.32.2 /diagnostics)"
  if [[ "$page" == *"<dd>Conectados</dd>"* ]]; then break; fi
  sleep 0.5
done
[[ "$page" == *"<dd>Conectados</dd>"* ]] || fail "the page does not show the connection"
echo "ok: the sensors reach a real broker"
