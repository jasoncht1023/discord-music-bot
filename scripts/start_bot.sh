#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PYTHON="$ROOT_DIR/venv/bin/python"
TOKEN_FILE="$ROOT_DIR/token.txt"
PID_FILE="$SCRIPT_DIR/musicbot.pid"
LOG_DIR="$ROOT_DIR/logs"
LOG_FILE="$LOG_DIR/bot-console.log"

if [[ ! -x "$PYTHON" ]]; then
    echo "Python virtualenv not found at $PYTHON. Create a virtualenv first." >&2
    exit 1
fi

if [[ ! -f "$TOKEN_FILE" ]]; then
    echo "Missing token file: $TOKEN_FILE" >&2
    exit 1
fi

if [[ -f "$PID_FILE" ]]; then
    read -r existing_pid < "$PID_FILE" || true
    if [[ "${existing_pid:-}" =~ ^[0-9]+$ ]] && kill -0 "$existing_pid" 2>/dev/null; then
        existing_args="$(ps -p "$existing_pid" -o args= 2>/dev/null || true)"
        if [[ "$existing_args" == *"$ROOT_DIR/musicbot.py"* ]]; then
            echo "Music bot is already running (pid $existing_pid)."
            exit 0
        fi
    fi
fi

mkdir -p "$LOG_DIR"
cd "$ROOT_DIR"
nohup "$PYTHON" "$ROOT_DIR/musicbot.py" >> "$LOG_FILE" 2>&1 < /dev/null &
bot_pid=$!
printf '%s\n' "$bot_pid" > "$PID_FILE"

sleep 2
if ! kill -0 "$bot_pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "Music bot exited during startup. Check $LOG_FILE." >&2
    exit 1
fi

echo "Music bot started in the background (pid $bot_pid)."
echo "Console output: $LOG_FILE"