#!/usr/bin/env bash
# Every fast check. Run it before each push.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -d .venv ]; then PATH="$PWD/.venv/bin:$PATH"; fi

ruff check .
ruff format --check .
mypy
python3 ci/check_version.py
pytest -q --cov --cov-report=term
