#!/usr/bin/env bash
# Build the image and test it on a network like the one of Home Assistant.
# Usage: ci/test-image.sh [amd64|aarch64]   Default: the architecture of this machine.
set -euo pipefail
cd "$(dirname "$0")/.."

STARTS=10
case "${1:-$(uname -m)}" in
  amd64 | x86_64) arch=amd64 platform=linux/amd64 ;;
  aarch64 | arm64) arch=aarch64 platform=linux/arm64 ;;
  *) echo "Unknown architecture" >&2; exit 2 ;;
esac

name="hf-ci-$$"
app_ip=172.30.33.10
cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null 2>&1 || true
  docker volume rm "$name" >/dev/null 2>&1 || true
  docker image rm "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  echo "FAILED: $1" >&2
  docker logs "$name" 2>&1 | tail -30 >&2 || true
  exit 1
}

start() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker run -d --name "$name" --platform "$platform" --network "$name" --ip "$app_ip" \
    -v "$name:/data" "$name" >/dev/null
  for _ in $(seq 60); do
    if docker logs "$name" 2>&1 | grep "Serving on" >/dev/null; then return 0; fi
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" = false ]; then
      fail "the app stopped with exit code $(docker inspect -f '{{.State.ExitCode}}' "$name")"
    fi
    sleep 0.25
  done
  fail "the app did not start in 15 seconds"
}

# Send a request from a given address. Prints the status, the redirect and the page.
request() {
  docker run --rm -i --platform "$platform" --network "$name" --ip "$1" \
    --entrypoint python3 "$name" - "$2" "${3:-}" <<'PY'
import http.client, sys
path, body = sys.argv[1], sys.argv[2]
connection = http.client.HTTPConnection("172.30.33.10", 8099, timeout=10)
headers = {"X-Ingress-Path": "/api/hassio_ingress/token"}
if body:
    headers["Content-Type"] = "application/x-www-form-urlencoded"
connection.request("POST" if body else "GET", path, body or None, headers)
response = connection.getresponse()
print(response.status, response.getheader("Location", ""))
print(response.read().decode())
PY
}

version="$(sed -n 's/^version: "\(.*\)"$/\1/p' home_finance/config.yaml)"
docker build -q --platform "$platform" --build-arg "BUILD_VERSION=$version" \
  --build-arg "BUILD_ARCH=$arch" -t "$name" home_finance >/dev/null
docker network create --subnet 172.30.32.0/23 "$name" >/dev/null
docker volume create "$name" >/dev/null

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

[[ "$(request 172.30.32.2 /accounts 'name=Invented&bank=Bank')" == "303 /api/hassio_ingress/token/accounts"* ]] \
  || fail "the account was not created"
docker kill "$name" >/dev/null
start
[[ "$(request 172.30.32.2 /accounts)" == *Invented* ]] || fail "data was lost"
echo "ok: data survives a hard stop and a new container"
