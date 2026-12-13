#!/usr/bin/env python3
"""RunPod 6-permutation reference-order benchmark (Tests A-F) for Qwen 2.1 block-causal attention.

Usage on RunPod:
    python scripts/benchmark_ref_order.py /workspace/elevation-data/projects/<PROJECT_ID> --option 1
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.comfy import ComfyClient
from studio.pipeline import Pipeline
from studio.quality import compare_images
from studio.storage import atomic_json, gpu_lock
from studio.v18 import seed_for
from studio.v22 import regenerate_materials

PERMUTATIONS = [
    ("A", "wood,acp,marble"),
    ("B", "wood,marble,acp"),
    ("C", "acp,wood,marble"),
    ("D", "acp,marble,wood"),
    ("E", "marble,wood,acp"),
    ("F", "marble,acp,wood"),
]


def run_benchmark(project_dir: Path, option: int) -> dict:
    from material_benchmark import run_benchmark as isolated
    return isolated(project_dir, option, dims=[768], crop_modes=["full"], cfgs=[3.0], orders=[order for _, order in PERMUTATIONS], source_denoises=[None])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Path to an existing V22 project folder")
    parser.add_argument("--option", type=int, default=1, choices=(1, 2))
    args = parser.parse_args()
    run_benchmark(args.project, args.option)


if __name__ == "__main__":
    main()
