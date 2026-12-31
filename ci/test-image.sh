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
