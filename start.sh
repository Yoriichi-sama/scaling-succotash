#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
DEFAULT_VOL="/workspace"; [[ -d /runpod-volume && ! -d /workspace ]] && DEFAULT_VOL="/runpod-volume"
export DATA_DIR="${DATA_DIR:-$DEFAULT_VOL/elevation-data}"
export COMFYUI_DIR="${COMFYUI_DIR:-$DEFAULT_VOL/elevation-comfy}"
export PYTHONUNBUFFERED=1
if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
  echo 'App runtime is missing. Run bash setup.sh in this folder first.' >&2
  exit 1
fi
mkdir -p "$DATA_DIR"
"$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/start_comfy.py" 2>&1 | tee -a "$DATA_DIR/comfy-engine.log"
