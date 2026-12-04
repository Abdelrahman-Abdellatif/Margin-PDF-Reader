#!/usr/bin/env bash
# Launch Margin (used by the app-menu entry and the `margin` command).
DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
exec "$DIR/.venv/bin/python" -m margin "$@"
