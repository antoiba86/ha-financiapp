#!/usr/bin/env bash
# Break the app in many small ways and count how many breaks the tests catch.
# Usage: ci/test-mutation.sh [report.md]
#        ci/test-mutation.sh --part 2/4 results.txt   Only some files. ci/mutation/report.py adds up.
set -euo pipefail
cd "$(dirname "$0")/.."

part=1/1
if [ "${1:-}" = --part ]; then part="$2" results="$3"; else report="${1:-/dev/null}"; fi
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
# Every file is in exactly one part. The largest goes first, each to the part with the least code,
# so that one more file does not put the slowest ones together.
modules="$(find app -name '*.py' -size +0 -exec wc -c {} + | grep -v ' total$' | sort -k1,1nr -k2 \
  | awk -v part="${part%/*}" -v parts="${part#*/}" '{
      least = 1
      for (i = 2; i <= parts; i++) if (size[i] + 0 < size[least] + 0) least = i
      size[least] += $1
      if (least == part) print $2
    }' \
  | sed 's/\.py$//; s#/#.#g')"
names=()
for module in $modules; do names+=("$module.x*"); done
if ! "$work/venv/bin/mutmut" run "${names[@]}" >"$work/log" 2>&1; then
  tail -c 3000 "$work/log" >&2
  exit 1
fi
# Leave out the files of the other parts. mutmut lists them as "not checked".
"$work/venv/bin/mutmut" results --all=1 \
  | grep -E "^ *($(echo "$modules" | paste -sd '|' - | sed 's/\./\\./g'))\.x" >"$work/results"
cd - >/dev/null
if [ "$part" != 1/1 ]; then cp "$work/results" "$results"; exit; fi
python3 ci/mutation/report.py "$work/results" | tee "$report"
