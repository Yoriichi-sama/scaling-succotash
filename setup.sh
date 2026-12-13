#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
DEFAULT_VOL="/workspace"
if [[ -d /runpod-volume && ! -d /workspace ]]; then DEFAULT_VOL="/runpod-volume"; fi
export DATA_DIR="${DATA_DIR:-$DEFAULT_VOL/elevation-data}"
export COMFYUI_DIR="${COMFYUI_DIR:-$DEFAULT_VOL/elevation-comfy}"
if [[ $(uname -s) != Linux ]]; then echo 'Run setup.sh inside your Linux NVIDIA GPU Pod.' >&2; exit 1; fi
if [[ ${EUID} -eq 0 ]]; then
  apt-get update
  apt-get install -y --no-install-recommends git curl ffmpeg python3-venv python3-dev build-essential libgl1 libglib2.0-0
fi
for tool in git curl ffmpeg ffprobe python3; do command -v "$tool" >/dev/null || { echo "Install missing system tool: $tool"; exit 1; }; done
python3 -m venv --system-site-packages "$APP_DIR/.venv"
PY="$APP_DIR/.venv/bin/python"
"$PY" -m pip install --upgrade pip wheel setuptools
# Verify all three packages together to catch the user's earlier TorchAudio mismatch.
if ! "$PY" -c 'import torch, torchvision, torchaudio; assert torch.version.cuda'; then
  "$PY" -m pip install --upgrade --force-reinstall torch==2.8.0 torchvision==0.23.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128
fi
mkdir -p "$DATA_DIR" "$(dirname "$COMFYUI_DIR")"
install_repo() {
  local url="$1" destination="$2" ref="$3"
  if [[ ! -d "$destination/.git" ]]; then
    if [[ -d "$destination" ]] && [[ -n $(ls -A "$destination") ]]; then echo "Directory is not an empty Git checkout: $destination"; exit 1; fi
    git init "$destination"
    git -C "$destination" remote add origin "$url"
    git -C "$destination" fetch --depth 1 origin "$ref"
    git -C "$destination" checkout --detach FETCH_HEAD
  fi
  if [[ -f "$destination/requirements.txt" ]]; then "$PY" -m pip install -r "$destination/requirements.txt"; fi
}
install_repo https://github.com/comfyanonymous/ComfyUI.git "$COMFYUI_DIR" "${COMFYUI_REF:-HEAD}"
mkdir -p "$COMFYUI_DIR/custom_nodes"
PY="$PY" bash scripts/install_wan_nodes.sh
mkdir -p "$COMFYUI_DIR/custom_nodes/studio_precision"
cp "$APP_DIR/custom_nodes/studio_precision/__init__.py" "$COMFYUI_DIR/custom_nodes/studio_precision/__init__.py"
"$PY" -m pip install -r requirements.txt
"$PY" -c 'import torch, torchvision, torchaudio; assert torch.cuda.is_available(), "CUDA GPU not available"; print(torch.cuda.get_device_name(0))'
"$PY" -m pip freeze > "$DATA_DIR/installed-packages.txt"
{
  echo ComfyUI
  git -C "$COMFYUI_DIR" rev-parse HEAD
  for repo in "$COMFYUI_DIR"/custom_nodes/*; do
    if [[ -d "$repo/.git" ]]; then echo "$repo"; git -C "$repo" rev-parse HEAD; fi
  done
} > "$DATA_DIR/installed-revisions.txt"
if ! command -v cloudflared >/dev/null; then
  mkdir -p "$APP_DIR/bin"
  case $(uname -m) in x86_64) arch=amd64;; aarch64|arm64) arch=arm64;; *) echo 'Unsupported cloudflared architecture'; exit 1;; esac
  curl --fail --location --retry 3 "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-$arch" --output "$APP_DIR/bin/cloudflared.part"
  chmod +x "$APP_DIR/bin/cloudflared.part"
  mv "$APP_DIR/bin/cloudflared.part" "$APP_DIR/bin/cloudflared"
fi
if [[ ${DOWNLOAD_GDRIVE_PRODUCTS:-1} == 1 ]]; then "$PY" scripts/download_products.py || true; fi
if [[ ${DOWNLOAD_MODELS:-1} == 1 ]]; then "$PY" scripts/download_models.py; fi
printf '\nSetup complete. Terminal 1: bash start.sh\nTerminal 2: bash run.sh\n'
