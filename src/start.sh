#!/bin/bash
# Run LED Raster Designer from source, with no build: starts the server and
# opens it in the browser. Works from any folder.
#
#   src/start.sh               http://127.0.0.1:8050
#   src/start.sh --port 8060   another port (passed on to app.py)
#
# It uses the same .venv as `make mac` (project root, Python 3.11) and lets
# the Makefile create it: a venv from plain `python3` fails in pip install
# when python3 is newer than the pinned dependencies allow.
set -e

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT_DIR="$(dirname "$SRC_DIR")"
PYTHON="$ROOT_DIR/.venv/bin/python3"

# Install only when something is missing, so a normal start is instant and
# works offline.
if ! "$PYTHON" -c "import flask, flask_socketio, PIL, numpy, reportlab, openpyxl" 2>/dev/null; then
    echo "Setting up the Python environment (first run only)..."
    make -C "$ROOT_DIR" deps
fi

PORT=8050
ARGS=("$@")
for i in "${!ARGS[@]}"; do
    case "${ARGS[$i]}" in
        --port)   PORT="${ARGS[$((i + 1))]:-$PORT}" ;;
        --port=*) PORT="${ARGS[$i]#--port=}" ;;
    esac
done
URL="http://127.0.0.1:$PORT"

# Open the browser once the server answers, not before: opening first shows
# a "can't connect" page. Gives up quietly after 30 seconds.
(
    for _ in $(seq 60); do
        if curl -s -o /dev/null "$URL"; then
            open "$URL" 2>/dev/null || xdg-open "$URL" 2>/dev/null
            exit 0
        fi
        sleep 0.5
    done
) &

echo "Starting LED Raster Designer on $URL (Ctrl-C to stop)"
cd "$SRC_DIR"
exec "$PYTHON" app.py "$@"
