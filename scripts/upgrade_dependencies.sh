#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PYTHON="$ROOT_DIR/venv/bin/python"
REQUIREMENTS_FILE="$ROOT_DIR/requirements.txt"
PID_FILE="$SCRIPT_DIR/musicbot.pid"

if [[ ! -x "$PYTHON" ]]; then
    echo "Python virtualenv not found at $PYTHON. Create a virtualenv first." >&2
    exit 1
fi

if [[ ! -f "$REQUIREMENTS_FILE" ]]; then
    echo "Requirements file not found at $REQUIREMENTS_FILE." >&2
    exit 1
fi

if [[ -f "$PID_FILE" ]]; then
    read -r bot_pid < "$PID_FILE" || true
    if [[ "${bot_pid:-}" =~ ^[0-9]+$ ]] && kill -0 "$bot_pid" 2>/dev/null; then
        process_args="$(ps -p "$bot_pid" -o args= 2>/dev/null || true)"
        if [[ "$process_args" == *"$ROOT_DIR/musicbot.py"* ]]; then
            echo "Stop the music bot before upgrading dependencies (pid $bot_pid)." >&2
            exit 1
        fi
    fi
fi

echo "Installing dependency versions from $REQUIREMENTS_FILE..."
"$PYTHON" -m pip install --upgrade -r "$REQUIREMENTS_FILE"
echo "Dependencies upgraded. Restart the music bot to use them."
