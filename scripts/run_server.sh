#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRETS_FILE="${ROGUEBENCH_SECRETS_FILE:-$HOME/.config/roguebench/secrets.env}"

if [ -f "$SECRETS_FILE" ]; then
    set -a
    # shellcheck disable=SC1090
    source "$SECRETS_FILE"
    set +a
fi

exec "$ROOT_DIR/.venv/bin/roguebench" serve \
    --host "${ROGUEBENCH_HOST:-0.0.0.0}" \
    --port "${ROGUEBENCH_PORT:-8788}"
