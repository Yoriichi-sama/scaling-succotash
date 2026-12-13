#!/usr/bin/env python3
"""Controlled RunPod GPU A/B test comparing STUDIO_MATERIAL_REF_MAX_DIM values (default: 512 vs 768).

Re-normalizes reference swatches for each resolution AND locks a fixed seed so only
reference resolution changes between runs.

Usage on RunPod:
    python scripts/ab_test_material_dim.py /workspace/elevation-data/projects/<PROJECT_ID> --option 1 --dims 512 768
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.comfy import ComfyClient
from studio.pipeline import Pipeline
from studio.quality import compare_images
from studio.storage import atomic_json, gpu_lock
from studio.v18 import seed_for
from studio.v22 import regenerate_materials


def run_ab_test(project_dir: Path, option: int, dims: list[int], fixed_seed: int | None = None) -> dict:
    from material_benchmark import run_benchmark as isolated
    return isolated(project_dir, option, dims=dims, crop_modes=["full"], cfgs=[3.0], orders=["wood,acp,marble"], source_denoises=[None], fixed_seed=fixed_seed)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Path to an existing V22 project folder")
    parser.add_argument("--option", type=int, default=1, choices=(1, 2), help="Design option to test (1 or 2)")
    parser.add_argument("--dims", type=int, nargs="+", default=[512, 768], help="Max material reference dimensions to compare")
    parser.add_argument("--seed", type=int, default=None, help="Explicit fixed seed (default: project's option seed)")
    args = parser.parse_args()
    run_ab_test(args.project, args.option, args.dims, fixed_seed=args.seed)


if __name__ == "__main__":
    main()
