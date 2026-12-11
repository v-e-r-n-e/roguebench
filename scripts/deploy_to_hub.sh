#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REMOTE_HOST="${ROGUEBENCH_HOST:-llm-hub}"
REMOTE_DIR="${ROGUEBENCH_REMOTE_DIR:-~/dev/roguebench}"

echo "Syncing $ROOT_DIR -> ${REMOTE_HOST}:${REMOTE_DIR}..."
rsync -avz --delete \
    --exclude '.git' \
    --exclude '.claude' \
    --exclude '.venv' \
    --exclude 'runtime' \
    --exclude 'data' \
    --exclude '__pycache__' \
    --exclude '*.pyc' \
    --exclude '*.egg-info' \
    --exclude 'uv.lock' \
    --exclude '.DS_Store' \
    "$ROOT_DIR/" "${REMOTE_HOST}:${REMOTE_DIR}/"

echo "Synced successfully."
