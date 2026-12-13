import json
import os
import socket
import sys
from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]


def main():
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA GPU unavailable")
    base_vol = "/runpod-volume" if Path("/runpod-volume").is_dir() and not Path("/workspace").is_dir() else "/workspace"
    data = Path(os.getenv("DATA_DIR", f"{base_vol}/elevation-data")).resolve()
    comfy = Path(os.getenv("COMFYUI_DIR", f"{base_vol}/elevation-comfy")).resolve()
    if not (comfy / "main.py").is_file():
        raise RuntimeError("Run setup.sh first")
    models = json.loads((ROOT / "models.json").read_text())
    search_roots = [data / "models", Path("/runpod-volume/elevation-data/models"), Path("/runpod-volume/models"), Path("/workspace/elevation-data/models"), Path("/models/models"), Path("/models")]
    for m in models:
        fname = Path(m["file"]).name
        target = data / "models" / m["folder"] / fname
        if not target.is_file():
            for sroot in search_roots:
                cand = sroot / m["folder"] / fname
                if not cand.is_file():
                    cand = sroot / fname
                if cand.is_file() and cand.stat().st_size > 0:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        target.symlink_to(cand.resolve())
                    except OSError:
                        pass
                    break
    missing = [Path(m["file"]).name for m in models if not (data / "models" / m["folder"] / Path(m["file"]).name).is_file()]
    if missing:
        raise RuntimeError("Missing models; run .venv/bin/python scripts/download_models.py: " + ", ".join(missing))
    for name in ("input", "comfy-output", "temp", "user", "projects"):
        (data / name).mkdir(parents=True, exist_ok=True)
    config = data / "extra_model_paths.yaml"
    categories = {m["folder"]: m["folder"] + "/" for m in models}
    wan_manifest = ROOT / "wan/models.json"
    for spec in (json.loads(wan_manifest.read_text()) if wan_manifest.is_file() else []):
        category = spec["folder"]
        (data / "models" / category).mkdir(parents=True, exist_ok=True)
        categories[category] = category + "/"
    config.write_text(yaml.safe_dump({"studio": {"base_path": str(data / "models"), "is_default": True, **categories}}))
    port = int(os.getenv("COMFYUI_PORT", "8188"))
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as exc:
            raise RuntimeError("ComfyUI port is already occupied. Stop the previous Wan/Comfy service first.") from exc
    command = [sys.executable, str(comfy / "main.py"), "--listen", "127.0.0.1", "--port", str(port),
               "--input-directory", str(data / "input"), "--output-directory", str(data / "comfy-output"),
               "--temp-directory", str(data / "temp"), "--user-directory", str(data / "user"),
               "--extra-model-paths-config", str(config), "--disable-auto-launch", "--cache-classic"]
    if os.getenv("COMFYUI_HIGHVRAM") == "1":
        command.append("--highvram")
    print("V18: reusable model nodes; fresh per-pass seeds; Qwen 2.1 KV caching disabled. Model release occurs at phase boundaries.", flush=True)
    os.chdir(comfy)
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
