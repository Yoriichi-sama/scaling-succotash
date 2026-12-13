#!/usr/bin/env bash
set -Eeuo pipefail
printf '[ALEX] Container entrypoint started. Architecture %s\n' "$(uname -m)"
trap 'code=$?; printf "Startup failed at line %s (exit %s). See the error immediately above.\n" "$LINENO" "$code" >&2' ERR

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -f .env ]]; then set -a; source .env; set +a; fi

# Detect persistent volume (/runpod-volume on RunPod Serverless, /workspace on RunPod Pods)
DEFAULT_VOL="/workspace"
if [[ -d /runpod-volume ]]; then
  DEFAULT_VOL="/runpod-volume"
fi
export DATA_DIR="${DATA_DIR:-$DEFAULT_VOL/elevation-data}"
export COMFYUI_DIR="${COMFYUI_DIR:-/opt/elevation-comfy}"
if [[ ! -d "$COMFYUI_DIR" ]]; then
  export COMFYUI_DIR="$DEFAULT_VOL/elevation-comfy"
fi
export STUDIO_GENERATION_MODE="${STUDIO_GENERATION_MODE:-v22}"
export MATERIAL_REPORTS=0
export STUDIO_GENERATION_MODE=v22
export STUDIO_R9_VISION_GROUNDING="${STUDIO_R9_VISION_GROUNDING:-0}"
export STUDIO_R9_ENFORCE_PROTECTED="${STUDIO_R9_ENFORCE_PROTECTED:-0}"
export STUDIO_UNSELECTED_MATERIAL_ACTION=preserve
export STUDIO_V22_USE_SOURCE_LATENT="${STUDIO_V22_USE_SOURCE_LATENT:-0}"
export STUDIO_V22_SHIFT_MODE="${STUDIO_V22_SHIFT_MODE:-fixed}"
export STUDIO_V22_KV_CACHE_DEVICE=off
export STUDIO_R9_MATERIAL_CFG="${STUDIO_R9_MATERIAL_CFG:-1.0}"
export COMFYUI_HIGHVRAM="${COMFYUI_HIGHVRAM:-0}"
export PORT="${PORT:-${PREVIEW_PORT:-8765}}"
export PORT_HEALTH="${PORT_HEALTH:-$PORT}"
export PYTHONUNBUFFERED=1

printf '[ALEX] mode=%s app=%s health=%s data=%s\n' "${SERVERLESS_MODE:-auto}" "$PORT" "$PORT_HEALTH" "$DATA_DIR"
mkdir -p "$DATA_DIR"

PY="$APP_DIR/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
fi

exec "$PY" -u "$APP_DIR/serverless_handler.py" "$@"
