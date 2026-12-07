#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r scripts/requirements.txt -c scripts/constraints.txt
exec .venv/bin/python scripts/postdeploy.py "$@"
