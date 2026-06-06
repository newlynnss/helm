#!/usr/bin/env bash
# ── Helm — Sea Scout Event Manager ──
# Run locally without Docker.
# Usage: ./run.sh [port]

set -e

PORT="${1:-8000}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${SCRIPT_DIR}/data"
VENV="${SCRIPT_DIR}/.venv"

# Create data directory
mkdir -p "$DATA_DIR"

# Find python
PYTHON=""
for cmd in python3.11 python3 python; do
    if command -v "$cmd" &>/dev/null; then
        version=$("$cmd" -c 'import sys; print(sys.version_info >= (3,11))' 2>/dev/null)
        if [ "$version" = "True" ]; then
            PYTHON="$cmd"
            break
        fi
    fi
done

if [ -z "$PYTHON" ]; then
    echo "ERROR: Python 3.11+ is required but not found."
    exit 1
fi

# Create virtual environment if needed
if [ ! -f "$VENV/bin/activate" ]; then
    echo "Creating virtual environment..."
    "$PYTHON" -m venv "$VENV"
fi

# Activate and install dependencies
# shellcheck disable=SC1091
source "$VENV/bin/activate"
echo "Installing dependencies..."
pip install -q -r "$SCRIPT_DIR/requirements.txt"

# Generate a secret key if not set
if [ -z "$SECRET_KEY" ]; then
    export SECRET_KEY
    SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
    echo "NOTE: Using a temporary SECRET_KEY. Set SECRET_KEY in your environment to persist sessions across restarts."
fi

export DATA_DIR

echo ""
echo "  ⚓  Helm is starting on http://localhost:${PORT}"
echo "      Data stored in: ${DATA_DIR}"
echo "      Press Ctrl+C to stop."
echo ""

python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --reload
