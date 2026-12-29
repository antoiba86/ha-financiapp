#!/usr/bin/env bash
# Check the writing of the documents that users read. Needs Docker and the network.
set -euo pipefail
cd "$(dirname "$0")/.."

docker run --rm -v "$PWD:/repo" -w /repo --entrypoint sh jdkato/vale:v3.33.2 -c \
  'vale sync && vale --output line README.md home_finance/DOCS.md home_finance/CHANGELOG.md'
echo "ok: prose"
