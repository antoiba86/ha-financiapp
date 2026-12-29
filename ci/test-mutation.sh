#!/usr/bin/env bash
# Break the app in many small ways and count how many breaks the tests catch.
# Usage: ci/test-mutation.sh [report.md]
set -euo pipefail
cd "$(dirname "$0")/.."

MINIMUM=80
report="${1:-/dev/null}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

python3 -m venv "$work/venv"
"$work/venv/bin/pip" install -q --disable-pip-version-check \
  -r home_finance/requirements.txt -r ci/mutation/requirements.txt

# mutmut names a mutant after its path, so app/ must be at the top, as it is in the image.
mkdir "$work/src"
cp -R home_finance/app tests ci/mutation/pyproject.toml "$work/src/"
# These tests need files outside app/.
(cd "$work/src/tests" && rm test_check_version.py test_docs.py test_mutation_report.py test_packaging.py)

cd "$work/src"
# Each test writes its own database, and the disk of a CI runner is slow. Use memory instead.
if [ -d /dev/shm ]; then export TMPDIR=/dev/shm; fi
if ! "$work/venv/bin/mutmut" run >"$work/log" 2>&1; then
  tail -c 3000 "$work/log" >&2
  exit 1
fi
"$work/venv/bin/mutmut" results --all=1 >"$work/results"
cd - >/dev/null
python3 ci/mutation/report.py "$work/results" "$MINIMUM" | tee "$report"
