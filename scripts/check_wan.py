"""Check the video runtime without starting a model download or inference."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio import wan_native, wan_pod
from studio.comfy import ComfyClient


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", action="store_true", help="Also inspect an already running local ComfyUI with staged models.")
    args = parser.parse_args()
    graph = wan_pod.graph("example.png","studio/check")
    declared = {Path(spec["file"]).name for spec in json.loads((ROOT/"wan/models.json").read_bytes())}
    used = {v for node in graph.values() for v in node["inputs"].values()
            if isinstance(v,str) and v.endswith(".safetensors")}
    if not declared or used != declared:
        raise RuntimeError(f"Graph/model manifest mismatch: {sorted(used ^ declared)}")
    for cmd, token in ((["ffmpeg","-hide_banner","-filters"],"minterpolate"),
                       (["ffmpeg","-hide_banner","-encoders"],"libx264"),
                       (["ffprobe","-version"],"ffprobe version")):
        result = subprocess.run(cmd, check=True, capture_output=True, timeout=30)
        if token.encode() not in result.stdout:
            raise RuntimeError(f"Missing FFmpeg feature: {token}")
    print(f"PASS graph refers to {len(used)} declared files. FFmpeg interpolation, H.264 and ffprobe are available.")
    if args.engine:
        backend = ComfyClient("http://127.0.0.1:" + str(int(os.getenv("COMFYUI_PORT","8188"))))
        wan_native.preflight(backend,graph)
        print("PASS local node registrations and advertised choices.")
    print("No inference submitted. A live render is still required.")


if __name__=="__main__":
    main()
