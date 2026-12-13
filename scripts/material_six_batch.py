#!/usr/bin/env python3
"""Run the six fixed material combinations on a Pod with ComfyUI already running."""
import argparse
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.comfy import ComfyClient
from studio.material_batch import run
from studio.storage import gpu_lock

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("--option", type=int, choices=(1, 2), default=1)
    parser.add_argument("--seed", type=int, default=777)
    args = parser.parse_args()
    data = Path(os.getenv("DATA_DIR", str(args.project.resolve().parent.parent)))
    backend = ComfyClient(os.getenv("COMFYUI_URL", "http://127.0.0.1:8188"), int(os.getenv("STAGE_TIMEOUT", "7200")), data)
    with gpu_lock(data):
        result = run(args.project, args.option, backend, seed=args.seed, progress=lambda msg: print(msg, flush=True))
    print(args.project / "material_comparisons" / result["run_id"] / "comparison.zip")
