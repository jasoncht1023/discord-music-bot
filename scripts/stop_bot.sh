#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PID_FILE="$SCRIPT_DIR/musicbot.pid"

if [[ ! -f "$PID_FILE" ]]; then
    echo "Music bot PID file not found. It may not be running."
    exit 0
fi

read -r bot_pid < "$PID_FILE" || true
if [[ ! "${bot_pid:-}" =~ ^[0-9]+$ ]]; then
    rm -f "$PID_FILE"
    echo "Removed invalid music bot PID file." >&2
    exit 1
fi

if ! kill -0 "$bot_pid" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "Music bot is not running. Removed stale PID file."
    exit 0
fi

process_args="$(ps -p "$bot_pid" -o args= 2>/dev/null || true)"
if [[ "$process_args" != *"$ROOT_DIR/musicbot.py"* ]]; then
    rm -f "$PID_FILE"
    echo "PID $bot_pid is not running this bot. Removed stale PID file without signaling it." >&2
    exit 1
fi

if ! kill -TERM "$bot_pid" 2>/dev/null; then
    if ! kill -0 "$bot_pid" 2>/dev/null; then
        rm -f "$PID_FILE"
        echo "Music bot already stopped. Removed stale PID file."
        exit 0
    fi
    echo "Could not signal music bot (pid $bot_pid)." >&2
    exit 1
fi

for ((attempt = 0; attempt < 30; attempt++)); do
    process_state="$(ps -p "$bot_pid" -o stat= 2>/dev/null || true)"
    if [[ -z "$process_state" || "$process_state" == Z* ]]; then
        rm -f "$PID_FILE"
        echo "Music bot stopped."
        exit 0
    fi
    sleep 1
done

echo "Music bot did not stop within 30 seconds (pid $bot_pid)." >&2
exit 1
