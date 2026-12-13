"""Ask the dedicated idle image engine to unload models and free runtime caches."""
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.comfy import ComfyClient
from studio.storage import gpu_lock


def main():
    data = Path(os.getenv('DATA_DIR', '/workspace/elevation-data'))
    backend = ComfyClient(os.getenv('COMFYUI_URL', 'http://127.0.0.1:8188'), data_dir=data)
    with gpu_lock(data):
        if not backend.release():
            raise RuntimeError('An image job is running or queued. Wait until it finishes before clearing memory.')
    print('Requested model unload and runtime cache clearing. Saved projects, outputs and model files are preserved.')
    print('ComfyUI processes this request in its worker. Restart start.sh once after installing this update to disable node-result caching.')


if __name__ == '__main__':
    main()
