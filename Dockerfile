FROM nvidia/cuda:12.8.0-cudnn-runtime-ubuntu22.04
# V22 R17 GitHub Load Balancing build
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_DIR=/elevation-studio-pod \
    COMFYUI_DIR=/opt/elevation-comfy \
    STUDIO_GENERATION_MODE=v22 \
    QWEN2511_PRECISION=bf16 \
    QWEN2511_DESIGN_STEPS=70 \
    QWEN21_MATERIAL_STEPS=50 \
    MATERIAL_REPORTS=0 \
    COMFYUI_HIGHVRAM=0 \
    SKIP_MODEL_SHA256=1 \
    DOWNLOAD_MODELS=1 \
    PRODUCTS_GDRIVE_ID="https://drive.google.com/file/d/1fAt0WNIgvbPTleZFciHkRwKUvPgpPfnR/view?usp=drive_link" \
    SERVERLESS_MODE=http \
    PORT=80

# 1. System dependencies and Python
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg git curl ca-certificates unzip python3 python3-venv python3-pip python3-dev build-essential \
    libgl1 libglib2.0-0 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /elevation-studio-pod
# Fail before installing large dependencies if this isn't the repository root.
COPY requirements.txt ./
RUN echo "[ALEX build 1/4] Python dependencies and CUDA wheels"
# 2. Main Studio + ComfyUI virtual environment (.venv) including gdown & runpod
RUN python3 -m venv /elevation-studio-pod/.venv && \
    /elevation-studio-pod/.venv/bin/python -m pip install --upgrade pip wheel setuptools && \
    /elevation-studio-pod/.venv/bin/python -m pip install \
      torch==2.8.0 torchvision==0.23.0 torchaudio==2.8.0 --index-url https://download.pytorch.org/whl/cu128 && \
    /elevation-studio-pod/.venv/bin/python -m pip install -r /elevation-studio-pod/requirements.txt

RUN echo "[ALEX build 2/4] ComfyUI dependencies"
# 4. Clone ComfyUI and required custom nodes (shallow --depth 1 to keep image small)
ARG COMFYUI_COMMIT=""
RUN git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git "$COMFYUI_DIR" && \
    if [ -n "$COMFYUI_COMMIT" ]; then git -C "$COMFYUI_DIR" fetch --depth 1 origin "$COMFYUI_COMMIT" && git -C "$COMFYUI_DIR" checkout --detach FETCH_HEAD; fi && \
    git -C "$COMFYUI_DIR" rev-parse HEAD > "$COMFYUI_DIR/studio-build-revision.txt" && \
    /elevation-studio-pod/.venv/bin/python -m pip install -r "$COMFYUI_DIR/requirements.txt" && \
    mkdir -p "$COMFYUI_DIR/custom_nodes" && \
    mkdir -p "$COMFYUI_DIR/custom_nodes/studio_precision"

ARG WAN_REF=HEAD
ARG KJ_REF=HEAD
ARG VHS_REF=HEAD
COPY scripts/install_wan_nodes.sh ./scripts/
RUN sed -i 's/\r$//' scripts/install_wan_nodes.sh && bash scripts/install_wan_nodes.sh
COPY wan/ ./wan/
# Keep frequently changed application files after dependency layers.
COPY VERSION docker_entrypoint.sh serverless_handler.py models.json vl-model.json ./
COPY studio/ ./studio/
COPY scripts/ ./scripts/
COPY web/ ./web/
COPY products/ ./products/
COPY custom_nodes/studio_precision/__init__.py /opt/elevation-comfy/custom_nodes/studio_precision/__init__.py
RUN echo "[ALEX build 3/4] Checking Studio entrypoint without a GPU" && \
    sed -i 's/\r$//' docker_entrypoint.sh && chmod +x docker_entrypoint.sh && \
    bash -n docker_entrypoint.sh && \
    .venv/bin/python -m compileall -q studio wan scripts serverless_handler.py && \
    .venv/bin/python -c "import serverless_handler, runpod, cv2, studio.wan_pod; print('Studio imports OK')" && \
    .venv/bin/python scripts/check_wan.py && \
    .venv/bin/python scripts/check_runpod.py

# Optional catalogue download is bounded. Runtime fallback remains enabled.
ARG DOWNLOAD_GDRIVE_PRODUCTS=1
ARG PRODUCTS_GDRIVE_URL="https://drive.google.com/file/d/1fAt0WNIgvbPTleZFciHkRwKUvPgpPfnR/view?usp=drive_link"
RUN if [ "$DOWNLOAD_GDRIVE_PRODUCTS" = "1" ]; then \
      timeout 120s /elevation-studio-pod/.venv/bin/python /elevation-studio-pod/scripts/download_products.py "$PRODUCTS_GDRIVE_URL" || \
      echo "Warning: Google Drive products download skipped during build; will retry on first project creation." ; \
    fi

RUN echo "[ALEX build 4/4] Image ready for Runpod testing" && cat VERSION
EXPOSE 80 8765
ENTRYPOINT ["/bin/bash", "/elevation-studio-pod/docker_entrypoint.sh"]
