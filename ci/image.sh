# Shared by test-image.sh and test-browser.sh: build the image and start it on a network like
# the one of Home Assistant. Pass the architecture as the first argument, or leave it out to use
# the one of this machine.

case "${1:-$(uname -m)}" in
  amd64 | x86_64) arch=amd64 platform=linux/amd64 ;;
  aarch64 | arm64) arch=aarch64 platform=linux/arm64 ;;
  *) echo "Unknown architecture" >&2; exit 2 ;;
esac

name="hf-ci-$$"
app_ip=172.30.33.10
cleanup() {
  docker rm -f "$name" "$name-proxy" "$name-mqtt" "$name-supervisor" >/dev/null 2>&1 || true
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
    -e SUPERVISOR_TOKEN=invented-token -v "$name:/data" "$name" >/dev/null
  for _ in $(seq 60); do
    if docker logs "$name" 2>&1 | grep "Serving on" >/dev/null; then return 0; fi
    if [ "$(docker inspect -f '{{.State.Running}}' "$name")" = false ]; then
      fail "the app stopped with exit code $(docker inspect -f '{{.State.ExitCode}}' "$name")"
    fi
    sleep 0.25
  done
  fail "the app did not start in 15 seconds"
}

version="$(sed -n 's/^version: "\(.*\)"$/\1/p' home_finance/config.yaml)"
docker build -q --platform "$platform" --build-arg "BUILD_VERSION=$version" \
  --build-arg "BUILD_ARCH=$arch" -t "$name" home_finance >/dev/null
docker network create --subnet 172.30.32.0/23 "$name" >/dev/null
docker volume create "$name" >/dev/null
# Home Assistant writes the options in this file.
intake_token=invented-token-for-the-tests
docker run --rm --platform "$platform" -v "$name:/data" --entrypoint sh "$name" \
  -c "echo '{\"intake_token\": \"$intake_token\", \"ollama_url\": \"http://172.30.32.2:11434\"}' > /data/options.json"
