#!/usr/bin/env bash
set -Eeuo pipefail
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"
if [[ -f .env ]]; then set -a; source .env; set +a; fi
DEFAULT_VOL="/workspace"; [[ -d /runpod-volume && ! -d /workspace ]] && DEFAULT_VOL="/runpod-volume"
export DATA_DIR="${DATA_DIR:-$DEFAULT_VOL/elevation-data}"
mkdir -p "$DATA_DIR"
# A genuinely isolated environment: older Hub/Transformers must not shadow Comfy's Diffusers.
python3 -m venv "$APP_DIR/.venv-vl"
VL_PY="$APP_DIR/.venv-vl/bin/python"
"$VL_PY" - <<'PY'
import sys,sysconfig
from pathlib import Path
cfg=Path(sys.prefix)/'pyvenv.cfg'
cfg.write_text(cfg.read_text().replace('include-system-site-packages = true','include-system-site-packages = false'))
(Path(sysconfig.get_path('purelib'))/'studio-app-runtime.pth').unlink(missing_ok=True)
PY
"$VL_PY" -m pip install --upgrade pip
if ! "$VL_PY" -c 'import torch, torchvision; assert torch.version.cuda'; then
  "$VL_PY" -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cu128
fi
"$VL_PY" -m pip install -r requirements-vl.txt
"$VL_PY" -m pip check
"$VL_PY" -c 'import torch; from transformers import Qwen3VLForConditionalGeneration, AutoModelForZeroShotObjectDetection, SamModel, SamProcessor; assert torch.cuda.is_available() and torch.cuda.is_bf16_supported(), "A BF16-capable NVIDIA CUDA GPU is required"'
"$VL_PY" -m pip freeze > "$DATA_DIR/vl-installed-packages.txt"
if [[ ${DOWNLOAD_MODELS:-1} == 1 ]]; then "$VL_PY" scripts/download_vl.py; fi
printf '\nVision environment ready. V18 setup also installs segmentation models.\n'
