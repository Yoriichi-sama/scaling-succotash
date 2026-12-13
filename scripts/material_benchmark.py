#!/usr/bin/env python3
"""Dedicated, isolated V22 material benchmark harness (never calls regenerate_materials).

Guarantees controlled experiments on RunPod:
- Reads the same immutable 2511 base design (never modifies project.json or option_*.png).
- Reads the same original catalog product files and normalizes them fresh per test case.
- Locks a single fixed seed across all runs.
- Changes ONLY the requested experimental parameter (dim, crop_mode, cfg, order, source_denoise).
- Records actual uploaded image dimensions and SHA-256 hashes for both building and swatches.
- Preserves every generated candidate and its exact workflow/prompt in an isolated folder.

Usage on RunPod:
    # Resolution A/B test (512 vs 768)
    python scripts/material_benchmark.py /workspace/elevation-data/projects/<PROJECT_ID> --option 1 --dims 512 768 --seed 777

    # CFG sweep (1.0 vs 2.0 vs 3.0)
    python scripts/material_benchmark.py /workspace/elevation-data/projects/<PROJECT_ID> --option 1 --cfgs 1.0 2.0 3.0 --seed 777

    # Reference-order 6-permutation benchmark
    python scripts/material_benchmark.py /workspace/elevation-data/projects/<PROJECT_ID> --option 1 --orders all --seed 777
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio import prompts_v18 as briefs
from studio import workflows
from studio.comfy import ComfyClient
from studio.images import normalize, restore_framing
from studio.quality import compare_images
from studio.storage import atomic_json, digest, gpu_lock
from studio.v18 import seed_for
from studio.v22 import build_material_placement_plan, _vision_runtime_analyzer

ALL_ORDERS = [
    "wood,acp,marble",
    "wood,marble,acp",
    "acp,wood,marble",
    "acp,marble,wood",
    "marble,wood,acp",
    "marble,acp,wood",
]


def _image_meta(path: Path) -> dict:
    with Image.open(path) as im:
        size = list(im.size)
    return {
        "path": str(path),
        "size": size,
        "sha256": digest(path),
    }


def run_benchmark(
    project_dir: Path,
    option: int,
    *,
    dims: list[int],
    crop_modes: list[str],
    cfgs: list[float],
    orders: list[str],
    source_denoises: list[float | None],
    fixed_seed: int | None = None,
    steps: int | None = None,
    backend: ComfyClient | None = None,
    catalog_root: Path | None = None,
    family_cases: list[str] | None = None,
) -> dict:
    project_dir = project_dir.resolve()
    cfg_path = project_dir / "project.json"
    if not cfg_path.is_file():
        raise FileNotFoundError(f"project.json not found in {project_dir}")

    # Load immutable snapshot of project config (never written back to project.json)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    base_design = project_dir / f"design_{option}.png"
    base_model = project_dir / "model" / f"design_{option}.png"
    if not base_design.is_file() or not base_model.is_file():
        raise FileNotFoundError(f"Immutable 2511 design_{option}.png is missing in {project_dir}")

    cat_root = (catalog_root or ROOT).resolve()
    data_dir = Path(os.getenv("DATA_DIR", str(project_dir.parent.parent))).resolve()
    if backend is None:
        backend = ComfyClient(
            os.getenv("COMFYUI_URL", "http://127.0.0.1:8188"),
            int(os.getenv("STAGE_TIMEOUT", "7200")),
            data_dir,
        )

    locked_seed = int(fixed_seed) if fixed_seed is not None else int(cfg.get("stage_seeds", {}).get(f"option_{option}", cfg.get("seed", 777)))
    run_steps = int(steps if steps is not None else cfg.get("sampling", {}).get("material_steps", 50))
    geometry = cfg.get("geometry")

    # Resolve immutable original product files once
    with gpu_lock(data_dir):
        if hasattr(backend, "release"):
            backend.release()
        base_plan = build_material_placement_plan(project_dir, cfg, option, base_image_path=base_design,
            vision_analyze_fn=_vision_runtime_analyzer(project_dir))
    raw_rows = cfg.get("direct_material_options", {}).get(str(option), [])
    path_by_id = {r["id"]: r.get("path") for r in raw_rows if r.get("path")}

    immutable_products = []
    for item in base_plan["assignments"]:
        src_rel = path_by_id.get(item["product_id"])
        if not src_rel:
            raise ValueError(f"Original source path missing for {item['product_id']}; cannot benchmark normalized copy")
        src_path = cat_root / src_rel
        if not src_path.is_file():
            raise FileNotFoundError(f"Original product file missing for {item['product_id']}: {src_path}")
        immutable_products.append({
            **item,
            "original_source": src_path,
            "original_source_meta": _image_meta(src_path),
        })

    bench_root = project_dir / "benchmarks" / f"option_{option}_{int(time.time())}"
    bench_root.mkdir(parents=True, exist_ok=True)
    building_meta = _image_meta(base_model)

    family_cases = family_cases or ["all"]
    available = {p["family"] for p in immutable_products}
    if not available:
        raise ValueError("No valid selected products to benchmark")
    for case in family_cases:
        requested = available if case == "all" else set(case.split(","))
        if not requested or not requested <= available:
            raise ValueError(f"Cannot benchmark {case}: available selected families={sorted(available)}")
    cases = list(itertools.product(dims, crop_modes, cfgs, orders, source_denoises, family_cases))
    results = []
    signatures = set()
    atomic_json(bench_root / "frozen_placement.json", base_plan)

    with gpu_lock(data_dir):
        building_upload = backend.upload(base_model)
        for idx, (dim, crop_mode, cfg_val, order_str, src_denoise, family_case) in enumerate(cases, 1):
            case_id = f"case_{idx:02d}_dim{dim}_{crop_mode}_cfg{cfg_val:g}_{order_str.replace(',', '-')}"
            case_id += "_families-" + family_case.replace(",", "-")
            if src_denoise is not None:
                case_id += f"_denoise{src_denoise:g}"
            case_dir = bench_root / case_id
            refs_dir = case_dir / "refs"
            refs_dir.mkdir(parents=True, exist_ok=True)

            # Order products for this test case
            fam_rank = {f.strip().lower(): i for i, f in enumerate(order_str.split(",")) if f.strip()}
            subset = [p for p in immutable_products if family_case == "all" or p["family"] in family_case.split(",")]
            ordered = sorted(subset, key=lambda x: fam_rank.get(x["family"].lower(), 99))

            # Freshly normalize each original product file for this exact test case

            ref_uploads = []
            uploaded_refs_meta = []
            case_assignments = []
            for token_idx, prod in enumerate(ordered, 2):
                norm_path = refs_dir / f"{prod['family']}_dim{dim}_{crop_mode}.png"
                normalize(prod["original_source"], norm_path, material=True, max_side=dim, crop_mode=crop_mode)
                upload_name = backend.upload(norm_path)
                ref_uploads.append(upload_name)
                uploaded_refs_meta.append({
                    "token": f"<image{token_idx}>",
                    "family": prod["family"],
                    "product_id": prod["product_id"],
                    "upload_name": upload_name,
                    "original_source": prod["original_source_meta"],
                    "uploaded_normalized": _image_meta(norm_path),
                })
                case_assignments.append({
                    **prod,
                    "image_token": f"<image{token_idx}>",
                })

            unselected_policy = "preserve" if family_case != "all" else os.getenv("STUDIO_UNSELECTED_MATERIAL_ACTION", "preserve")
            prompt = briefs.v22_single_pass_material_prompt(
                case_assignments,
                unselected_action=unselected_policy,
                protected_regions=base_plan.get("protected_regions"),
            )
            neg_prompt = briefs.V22_MATERIAL_NEGATIVE if cfg_val > 1.0 else ""

            graph = workflows.v22_material_pass_graph(
                building_upload,
                ref_uploads,
                prompt,
                locked_seed,
                f"studio/benchmark/{project_dir.name}/{case_id}",
                steps=run_steps,
                cfg=cfg_val,
                negative_prompt=neg_prompt,
                use_source_latent=(src_denoise is not None),
                source_denoise=(src_denoise if src_denoise is not None else 1.0),
                cache_device=os.getenv("STUDIO_V22_KV_CACHE_DEVICE", "off"),
                cache_dtype=os.getenv("STUDIO_V22_KV_CACHE_DTYPE", "default"),
                shift_mode=os.getenv("STUDIO_V22_SHIFT_MODE", "fixed"),
                canvas_size=building_meta["size"],
            )
            signature = (tuple(r["uploaded_normalized"]["sha256"] for r in uploaded_refs_meta),
                         prompt, neg_prompt, cfg_val, src_denoise, run_steps, locked_seed,
                         os.getenv("STUDIO_V22_SHIFT_MODE", "fixed"))
            if signature in signatures:
                print(f"SKIP {case_id}: identical effective inputs to earlier case", flush=True)
                continue
            signatures.add(signature)
            atomic_json(case_dir / "workflow.json", graph)

            raw_out = case_dir / "candidate_model.png"
            final_out = case_dir / "candidate.png"
            state_file = case_dir / "state.json"

            started = time.monotonic()
            backend.execute(graph, raw_out, state_file, retry_failed=False)
            elapsed = round(time.monotonic() - started, 2)

            if geometry:
                restore_framing(raw_out, final_out, geometry)
            else:
                final_out.write_bytes(raw_out.read_bytes())

            metrics = compare_images(base_design, final_out)
            record = {
                "case_id": case_id,
                "parameters": {
                    "dim": dim,
                    "crop_mode": crop_mode,
                    "cfg": cfg_val,
                    "order": order_str,
                    "families": family_case,
                    "source_denoise": src_denoise,
                    "seed": locked_seed,
                    "steps": run_steps,
                },
                "building_input": {
                    "upload_name": building_upload,
                    **building_meta,
                },
                "uploaded_references": uploaded_refs_meta,
                "candidate_output": _image_meta(final_out),
                "elapsed_seconds": elapsed,
                "metrics_vs_base_design": metrics,
                "prompt": prompt,
                "negative_prompt": neg_prompt,
            }
            atomic_json(case_dir / "case_report.json", record)
            results.append(record)
            print(json.dumps({
                "case_id": case_id,
                "seed": locked_seed,
                "dim": dim,
                "cfg": cfg_val,
                "order": order_str,
                "uploaded_ref_sizes": [r["uploaded_normalized"]["size"] for r in uploaded_refs_meta],
                "elapsed_seconds": elapsed,
                "mae": metrics.get("mean_absolute_rgb_difference"),
            }), flush=True)

    summary = {
        "project": project_dir.name,
        "option": option,
        "locked_seed": locked_seed,
        "base_design": _image_meta(base_design),
        "cases_count": len(results),
        "results": results,
    }
    atomic_json(bench_root / "benchmark_summary.json", summary)
    print(f"Benchmark complete. All candidates preserved in: {bench_root}", flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="Path to an existing V22 project folder")
    parser.add_argument("--option", type=int, default=1, choices=(1, 2))
    parser.add_argument("--dims", type=int, nargs="+", default=[512, 768])
    parser.add_argument("--crop-modes", nargs="+", default=["full"], choices=("full", "margin_trim", "center_square"))
    parser.add_argument("--cfgs", type=float, nargs="+", default=[1.0])
    parser.add_argument("--orders", nargs="+", default=["wood,acp,marble"], help="Family orders or 'all' for all 6 permutations")
    parser.add_argument("--source-denoises", nargs="+", default=["none"], help="Float denoise values or 'none' for native empty latent")
    parser.add_argument("--families", nargs="+", default=["all"], help="Each case: all, wood, acp, marble, or a comma-separated subset")
    parser.add_argument("--seed", type=int, default=None, help="Fixed seed for all cases")
    parser.add_argument("--steps", type=int, default=None, help="Sampling steps (default: project material_steps)")
    args = parser.parse_args()

    orders = ALL_ORDERS if args.orders == ["all"] else args.orders
    denoises = [None if str(v).lower() == "none" else float(v) for v in args.source_denoises]

    run_benchmark(
        args.project,
        args.option,
        dims=args.dims,
        crop_modes=args.crop_modes,
        cfgs=args.cfgs,
        orders=orders,
        source_denoises=denoises,
        fixed_seed=args.seed,
        family_cases=args.families,
        steps=args.steps,
    )


if __name__ == "__main__":
    main()
