"""GPU memory admission for analysis workers, called under Studio's GPU lock."""
import os
import time
import requests


def require_gpu_memory(torch, required_bytes):
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA is unavailable; analysis will not silently run on CPU.')
    free = torch.cuda.mem_get_info()[0]
    if free > required_bytes:
        return free
    url = os.getenv('COMFYUI_URL', 'http://127.0.0.1:8188').rstrip('/')
    response = requests.get(url+'/queue', timeout=10)
    response.raise_for_status()
    queue = response.json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI is busy; refusing to unload an active generation for analysis.')
    response = requests.post(url+'/free', json={'unload_models':True,'free_memory':True}, timeout=10)
    response.raise_for_status()
    started = time.monotonic()
    timeout = float(os.getenv('STUDIO_GPU_HANDOFF_TIMEOUT','90'))
    if not 0 < timeout <= 600:
        raise ValueError('STUDIO_GPU_HANDOFF_TIMEOUT must be between 0 and 600 seconds')
    while time.monotonic()-started < timeout:
        free = torch.cuda.mem_get_info()[0]
        if free > required_bytes:
            print(f'GPU handoff ready after {time.monotonic()-started:.2f}s; free={free/1024**3:.2f} GiB',flush=True)
            return free
        time.sleep(.5)
    raise RuntimeError(f'GPU memory handoff timed out: {free/1024**3:.1f} GiB free, '
                       f'more than {required_bytes/1024**3:g} GiB required. '
                       'Check other GPU processes; saved images are preserved. No CPU fallback was used.')
