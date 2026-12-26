#!/bin/sh
cd "$(dirname "$0")" || exit 1
[ -d .venv ] || python3 -m venv .venv
.venv/bin/python -m pip install -U -r requirements.txt
exec .venv/bin/python -m dubgame --share
