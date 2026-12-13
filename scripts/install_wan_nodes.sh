#!/usr/bin/env bash
set -euo pipefail
PY="${PY:-.venv/bin/python}"
: "${COMFYUI_DIR:?Set COMFYUI_DIR first}"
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
mkdir -p "$COMFYUI_DIR/custom_nodes"
install_repo https://github.com/kijai/ComfyUI-WanVideoWrapper.git "$COMFYUI_DIR/custom_nodes/ComfyUI-WanVideoWrapper" "${WAN_REF:-HEAD}"
install_repo https://github.com/kijai/ComfyUI-KJNodes.git "$COMFYUI_DIR/custom_nodes/ComfyUI-KJNodes" "${KJ_REF:-HEAD}"
install_repo https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite.git "$COMFYUI_DIR/custom_nodes/ComfyUI-VideoHelperSuite" "${VHS_REF:-HEAD}"
for repo in ComfyUI-WanVideoWrapper ComfyUI-KJNodes ComfyUI-VideoHelperSuite; do
    git -C "$COMFYUI_DIR/custom_nodes/$repo" rev-parse HEAD > "$COMFYUI_DIR/$repo-revision.txt"
done
ffmpeg -version >/dev/null
ffprobe -version >/dev/null
