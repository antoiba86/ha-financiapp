#!/usr/bin/env bash
# Test the real image in a browser, through a proxy that does what Home Assistant ingress does.
# Usage: ci/test-browser.sh [pytest options]
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -d .venv ]; then PATH="$PWD/.venv/bin:$PATH"; fi

# shellcheck source=ci/image.sh
source ci/image.sh ""

start
# The proxy has the ingress address. Only this computer can reach its port.
docker run -d --name "$name-proxy" --platform "$platform" --network "$name" --ip 172.30.32.2 \
  -p 127.0.0.1::8080 --entrypoint python3 "$name" -c "$(cat e2e/ingress_proxy.py)" >/dev/null
address="$(docker port "$name-proxy" 8080/tcp | head -1)"
for _ in $(seq 60); do
  if curl -fs "http://$address/api/hassio_ingress/token/" >/dev/null; then break; fi
  sleep 0.25
done

pytest e2e --base-url "http://$address" --screenshot only-on-failure "$@" \
  || fail "the browser tests"
