"""Download a standard HF snapshot; no executable repository code is used."""
import json
import os
import importlib.util
from pathlib import Path
# Some Pod templates enable this optional downloader without installing it.
# Set the fallback before importing the Hub, which reads this flag on import.
if os.getenv('HF_HUB_ENABLE_HF_TRANSFER', '').upper() in ('1', 'ON', 'YES', 'TRUE') and importlib.util.find_spec('hf_transfer') is None:
    os.environ['HF_HUB_ENABLE_HF_TRANSFER'] = '0'
    print('hf_transfer is unavailable; using the standard Hugging Face downloader.', flush=True)
from huggingface_hub import snapshot_download, HfApi


def main():
    root = Path(__file__).resolve().parents[1]
    spec = json.loads((root / 'vl-model.json').read_text())
    data_default = '/runpod-volume/elevation-data' if Path('/runpod-volume').is_dir() and not Path('/workspace').is_dir() else '/workspace/elevation-data'
    data = Path(os.getenv('DATA_DIR', data_default))
    target = Path(os.getenv('QWEN_VL_MODEL_DIR', str(data / 'models/qwen3-vl-8b-instruct')))
    if not (target / 'config.json').is_file():
        for cand in (
            Path('/runpod-volume/elevation-data/models/qwen3-vl-8b-instruct'),
            Path('/runpod-volume/models/qwen3-vl-8b-instruct'),
            Path('/workspace/elevation-data/models/qwen3-vl-8b-instruct'),
            Path('/models/models/qwen3-vl-8b-instruct'),
            Path('/models/qwen3-vl-8b-instruct'),
        ):
            if (cand / 'config.json').is_file() and any(cand.glob('*.safetensors')) and cand.resolve() != target.resolve():
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    if not target.exists():
                        target.symlink_to(cand.resolve(), target_is_directory=True)
                except OSError:
                    pass
                break
    if (target / 'config.json').is_file() and any(target.glob('*.safetensors')):
        print('Using existing Qwen3-VL:', target, flush=True)
        return
    receipt = target / 'download-revision.json'
    # Reuse the initially resolved commit on repeat setup unless revision is explicit.
    saved = json.loads(receipt.read_text()) if receipt.is_file() else {}
    revision = os.getenv('QWEN_VL_REVISION') or saved.get('revision') or HfApi().model_info(spec['repo']).sha
    snapshot_download(repo_id=spec['repo'], revision=revision, local_dir=target,
                      allow_patterns=['*.json', '*.txt', '*.safetensors', '*.model', '*.jinja'])
    receipt.write_text(json.dumps({'repo': spec['repo'], 'revision': revision}, indent=2))
    print('Qwen3-VL ready:', target, 'revision:', revision, flush=True)


if __name__ == '__main__':
    main()
