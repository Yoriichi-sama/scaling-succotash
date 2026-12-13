#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
DEFAULT_VOL="/workspace"; [[ -d /runpod-volume && ! -d /workspace ]] && DEFAULT_VOL="/runpod-volume"
export DATA_DIR="${DATA_DIR:-$DEFAULT_VOL/elevation-data}"
export PYTHONUNBUFFERED=1
if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
  echo 'App runtime is missing. Run bash setup.sh in this folder first.' >&2
  exit 1
fi
if [[ $# == 0 ]]; then
  exec "$APP_DIR/.venv/bin/python" "$APP_DIR/web.py"
fi
if [[ $1 == --web ]]; then
  shift
  exec "$APP_DIR/.venv/bin/python" "$APP_DIR/web.py" "$@"
fi
if [[ $1 == --cli ]]; then shift; fi
exec "$APP_DIR/.venv/bin/python" "$APP_DIR/cli.py" "$@"
