"""Six isolated Qwen 2.1 comparisons using one saved 2511 design.

No production configuration or outputs are rewritten. No visual rejection or retry.
Caller owns the global GPU lock; CLI and browser worker acquire it exactly once.
"""
import io
import json
import math
import os
import re
import random
from collections import Counter
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from PIL import Image
from . import prompts_v18, workflows, v22
from .images import normalize, restore_framing
from .quality import compare_images
from .storage import ROOT, atomic_json, digest, saved_design_files, load_active_catalog

CASES = (
    ("wood", "Wood only", ("wood",)),
    ("acp", "Solid Colour only", ("acp",)),
    ("marble", "Marble only", ("marble",)),
    ("wood-acp", "Wood + Solid Colour", ("wood", "acp")),
    ("wood-marble", "Wood + Marble", ("wood", "marble")),
    ("all", "Wood + Solid Colour + Marble", ("wood", "acp", "marble")),
)
FAMILIES = ("wood", "acp", "marble")
RUN_ID = re.compile(r"[0-9a-f]{32}")
PAIR_CASE = ("acp-marble", "Solid Colour + Marble", ("acp", "marble"))
RANDOM_CASES = (*CASES[:5], PAIR_CASE, CASES[5])
RANDOM_CASE_MAP = {case[0]: case for case in RANDOM_CASES}


def random_cases(key):
    if key == "all-tests":
        return RANDOM_CASES
    if not isinstance(key, str) or key not in RANDOM_CASE_MAP:
        raise ValueError("Unknown material test combination")
    return (RANDOM_CASE_MAP[key],)


def random_skus(key, *, catalog_root=None, seed=-1):
    """Sample one readable, unique catalog SKU per required family, never substitute another family."""
    catalog_root = Path(catalog_root or ROOT).resolve()
    cases = random_cases(key)
    required = {fam for _, _, fams in cases for fam in fams}
    catalog = load_active_catalog(catalog_root)
    result = {}
    for fam in FAMILIES:
        if fam not in required:
            continue
        rows = catalog.get(fam, [])
        counts = Counter(r.get("id") for r in rows if isinstance(r.get("id"), str))
        candidates = [r for r in rows if isinstance(r.get("id"), str) and r["id"] and counts[r["id"]] == 1]
        if seed == -1:
            random.SystemRandom().shuffle(candidates)
        else:
            candidates.sort(key=lambda row: row["id"])
            random.Random(f"v22-create:{seed}:{fam}").shuffle(candidates)
        for row in candidates:
            try:
                src = (catalog_root / row["path"]).resolve()
                if not src.is_relative_to(catalog_root) or not src.is_file():
                    continue
                with Image.open(src) as image:
                    image.verify()
            except (OSError, ValueError, TypeError, KeyError, Image.DecompressionBombError):
                continue
            result[fam] = row["id"]
            break
        else:
            label = "solid colour" if fam=="acp" else fam
            folder = "solid" if fam=="acp" else fam
            raise ValueError(f"No valid {label} catalog texture available. Add or restore products/{folder} before running this test.")
    return result


def random_creation_skus(key, *, catalog_root=None, seed=-1):
    """Resolve exactly one of the seven cases; explicitly omit other families."""
    if not isinstance(key, str) or key not in RANDOM_CASE_MAP:
        raise ValueError("Choose one material combination for the new design")
    selected = random_skus(key, catalog_root=catalog_root, seed=seed)
    return {"primary_wood": selected.get("wood"),
            "primary_acp": selected.get("acp"),
            "marble": selected.get("marble")}


PUBLIC_FILES = {"baseline.png", "comparison.zip", "summary.json"} | {f"{key}.png" for key, _, _ in (*CASES, PAIR_CASE)}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def eligible_options(project, cfg):
    if cfg.get("generation_mode") != v22.MODE:
        return []
    saved = saved_design_files(project)
    return [i for i in (1, 2) if f"design_{i}.png" in saved and
            (project / "model" / f"design_{i}.png" if cfg.get("geometry") else project / f"design_{i}.png").is_file()]


def new_run_id():
    return uuid.uuid4().hex


def run_path(project, run_id):
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("Invalid comparison run")
    root = Path(project).resolve()
    path = root / "material_comparisons" / run_id
    if path.resolve() != path or path.parent.resolve() != path.parent:
        raise ValueError("Invalid comparison directory")
    return path


def latest(project):
    try:
        pointer = read_json(Path(project) / "material_comparisons" / "latest.json")
        return read_json(run_path(project, pointer["run_id"]) / "summary.json")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def public_file(project, run_id, filename):
    if filename not in PUBLIC_FILES:
        raise FileNotFoundError("Unknown comparison file")
    root = run_path(project, run_id)
    path = root / filename
    if not path.is_file() or path.is_symlink() or path.resolve().parent != root:
        raise FileNotFoundError("Comparison file not ready")
    return path


def meta(path):
    with Image.open(path) as im:
        return {"size": list(im.size), "sha256": digest(path)}


def validate(project, option, *, catalog_root=None, selected_skus=None):
    project = Path(project).resolve()
    catalog_root = Path(catalog_root or ROOT).resolve()
    cfg = read_json(project / "project.json")
    if type(option) is not int or option not in eligible_options(project, cfg):
        raise ValueError("Choose a completed, verified V22 2511 design")
    if selected_skus is not None:
        if not isinstance(selected_skus, dict) or set(selected_skus) - set(FAMILIES):
            raise ValueError("Choose one catalog SKU per selected material family")
        catalog = load_active_catalog(catalog_root)
        selected = {}
        for fam in FAMILIES:
            sku = selected_skus.get(fam)
            if sku is None:
                continue
            if not isinstance(sku, str) or not sku:
                raise ValueError(f"Invalid {fam} SKU")
            matches = [r for r in catalog.get(fam, []) if r["id"] == sku]
            if len(matches) != 1:
                raise ValueError(f"Unavailable or ambiguous {fam} SKU: {sku}")
            row = dict(matches[0], family=fam, role="marble accent" if fam == "marble" else f"primary {fam}")
            src = (catalog_root / row["path"]).resolve()
            if not src.is_relative_to(catalog_root) or not src.is_file():
                raise ValueError(f"Missing original {fam} swatch")
            with Image.open(src) as image:
                image.verify()
            selected[fam] = (row, src)
        if not selected:
            raise ValueError("Select at least one material")
        return cfg, selected
    rows = cfg.get("direct_material_options", {}).get(str(option), [])
    selected = {}
    for row in rows:
        fam = row.get("family")
        if fam not in FAMILIES or "secondary" in str(row.get("role", "")).lower():
            continue
        if fam in selected:
            raise ValueError(f"Select exactly one primary {fam} SKU for the comparison")
        src = (catalog_root / str(row.get("path") or "")).resolve()
        ref = (project / str(row.get("reference") or "")).resolve()
        if not src.is_relative_to(catalog_root) or not src.is_file():
            raise ValueError(f"Original {fam} swatch is missing for {row.get('id')}. Restore the catalog and reselect the SKU.")
        if not ref.is_relative_to(project) or not ref.is_file():
            raise ValueError(f"Prepared {fam} reference missing. Reselect the SKU in material regeneration.")
        with Image.open(src) as image:
            image.verify()
        selected[fam] = (row, src)
    missing = [fam for fam in FAMILIES if fam not in selected]
    if missing:
        raise ValueError("Select one valid saved SKU per family first. Missing: " + ", ".join(missing))
    return cfg, selected


def run(project, option, backend, *, seed=777, run_id=None, progress=lambda _: None,
        catalog_root=None, vision_factory=None, selected_skus=None, random_case=None):
    project = Path(project).resolve()
    run_id = run_id or new_run_id()
    folder = run_path(project, run_id)
    requested_cases = random_cases(random_case) if random_case is not None else CASES
    folder.mkdir(parents=True, exist_ok=False)
    summary = {"run_id": run_id, "option": option, "status": "running", "seed": seed,
               "cases": [{"key": key, "label": label, "families": list(fams), "status": "pending"}
                         for key, label, fams in requested_cases],
               "note": "Raw Qwen material edits, restored to public framing only; no protected-box compositing. Not SKU verification."}
    def save():
        atomic_json(folder / "summary.json", summary)
    save()
    atomic_json(folder.parent / "latest.json", {"run_id": run_id})
    current = None
    try:
        if type(seed) is not int or not 0 <= seed <= 2**53 - 1:
            raise ValueError("Seed must be an integer from 0 to 2^53-1")
        if random_case is not None:
            if selected_skus is None:
                selected_skus = random_skus(random_case, catalog_root=catalog_root)
            required = {fam for _, _, fams in requested_cases for fam in fams}
            if set(selected_skus) != required:
                raise ValueError("Random test references do not match the chosen combination")
            summary["random_case"] = random_case
        cfg, selected = validate(project, option, catalog_root=catalog_root, selected_skus=selected_skus)
        families = tuple(selected)
        cases = requested_cases if random_case is not None else (CASES if len(families) == 3 else tuple(c for c in (*CASES, PAIR_CASE) if set(c[2]).issubset(families)))
        summary["cases"] = [{"key": key, "label": label, "families": list(fams), "status": "pending"} for key, label, fams in cases]
        from .material_contract import settings
        resolved = settings(cfg)
        steps = resolved["steps"]
        guidance = resolved["cfg"]
        dim = int(os.getenv("STUDIO_MATERIAL_REF_MAX_DIM", "768"))
        if not 1 <= steps <= 200 or not math.isfinite(guidance) or not 1 <= guidance <= 5 or not 32 <= dim <= 4096:
            raise ValueError("Invalid comparison sampling configuration")
        summary["settings"] = {"steps": steps, "cfg": guidance, "reference_max_dim": dim,
                               "crop_mode": os.getenv("STUDIO_MATERIAL_REF_CROP_MODE", "full"),
                               "sampler": "euler", "scheduler": "simple", "denoise": resolved["denoise"] if resolved["source_latent"] else 1.0,
                               "shift_mode": resolved["shift_mode"], "cache_device": resolved["cache_device"], "precision": "bf16",
                               "source_latent": resolved["source_latent"], "unselected_action": "preserve"}
        progress("Freezing 2511 design and selected original swatches")
        base = project / f"design_{option}.png"
        model = project / "model" / base.name if cfg.get("geometry") else base
        shutil.copyfile(base, folder / "baseline.png")
        shutil.copyfile(model, folder / "baseline_model.png")
        summary["baseline"] = meta(folder / "baseline.png")
        summary["baseline_model"] = meta(folder / "baseline_model.png")
        refs = folder / "refs"
        refs.mkdir()
        from .reference_integrity import source_bytes
        for fam, (row, src) in selected.items():
            data, sha = source_bytes(src, row, cfg)
            row["source_sha256"] = sha
            normalize(io.BytesIO(data), refs / f"{fam}.png", material=True)
        summary["products"] = {fam: {"id": row["id"], "name": row["name"],
                                       "original_sha256": row["source_sha256"], **meta(refs / f"{fam}.png")}
                               for fam, (row, src) in selected.items()}
        save()
        if hasattr(backend, "release") and backend.release() is False:
            raise RuntimeError("ComfyUI is busy; no comparison started")
        progress("Analyzing the saved 2511 design once")
        analyzer = (vision_factory or v22._vision_runtime_analyzer)(project)
        plan_cfg = {**cfg, "direct_material_options": {str(option): [dict(row, reference=f"refs/{fam}.png") for fam, (row, _) in selected.items()]}}
        plan = v22.build_material_placement_plan(folder, plan_cfg, option,
                base_image_path=folder / "baseline.png", vision_analyze_fn=analyzer)
        assignments = {row["family"]: row for row in plan["assignments"]}
        if set(assignments) != set(families) or any(assignments[f]["product_id"] != selected[f][0]["id"] for f in families):
            raise ValueError("The frozen placement plan does not contain all selected SKUs")
        atomic_json(folder / "frozen_placement.json", plan)
        building = backend.upload(folder / "baseline_model.png")
        uploads = {fam: backend.upload(refs / f"{fam}.png") for fam in families}
        for idx, current in enumerate(summary["cases"], 1):
            key, label, fams = current["key"], current["label"], current["families"]
            current.update(status="running")
            save()
            progress(f"Material comparison {idx}/{len(cases)}: {label}")
            prompt = prompts_v18.v22_single_pass_material_prompt([assignments[f] for f in fams],
                        unselected_action="preserve", protected_regions=plan.get("protected_regions"))
            negative = (os.getenv("STUDIO_R9_MATERIAL_NEGATIVE") or prompts_v18.V22_MATERIAL_NEGATIVE) if guidance > 1 else ""
            graph = workflows.v22_material_pass_graph(building, [uploads[f] for f in fams], prompt, seed,
                        f"studio/comparison/{project.name}/{run_id}/{key}", steps=steps, cfg=guidance,
                        negative_prompt=negative, use_source_latent=resolved["source_latent"], source_denoise=resolved["denoise"], cache_device=resolved["cache_device"], cache_dtype=resolved["cache_dtype"], shift_mode=resolved["shift_mode"],
                        canvas_size=summary["baseline_model"]["size"])
            case_dir = folder / key
            case_dir.mkdir()
            manifest = {"seed": seed, "settings": summary["settings"], "building_upload": building,
                        "building_sha256": summary["baseline_model"]["sha256"],
                        "references": [{"token": f"<image{i}>", "family": fam, "upload": uploads[fam],
                                        **summary["products"][fam]} for i, fam in enumerate(fams, 2)],
                        "prompt": prompt, "negative_prompt": negative}
            atomic_json(case_dir / "inputs.json", manifest)
            atomic_json(case_dir / "workflow.json", graph)
            if hasattr(backend, "preflight"):
                backend.preflight(sorted({node["class_type"] for node in graph.values()}))
            start = time.monotonic()
            raw = case_dir / "candidate_model.png"
            backend.execute(graph, raw, case_dir / "state.json", retry_failed=False)
            final = folder / f"{key}.png"
            if cfg.get("geometry"):
                restore_framing(raw, final, cfg["geometry"])
            else:
                shutil.copyfile(raw, final)
            current.update(status="complete", file=final.name, output=meta(final),
                           elapsed_seconds=round(time.monotonic() - start, 2),
                           diagnostics=compare_images(folder / "baseline.png", final))
            from .finish_review import add_finish_review
            from .quality import evaluate_material_pass
            review = evaluate_material_pass(folder/"baseline.png",final,folder/"baseline.png",key)
            add_finish_review(review,folder/"baseline.png",final,[assignments[f] for f in fams],
                              [refs/f"{f}.png" for f in fams])
            current["diagnostics"]["finish_checks"] = review.get("finish_checks",{})
            notes = review.get("warnings",[]) + review.get("defects",[])
            if notes:
                current["diagnostics"].update(status="review_needed",warning=" ".join(notes))
            save()
            current = None
        summary["status"] = "complete"
        tmp = folder / "comparison.zip.part"
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file() and path != tmp and path.name not in {"comparison.zip", "state.json", "summary.json"}:
                    archive.write(path, path.relative_to(folder))
            archive.writestr("summary.json", json.dumps(summary, indent=2))
        tmp.replace(folder / "comparison.zip")
        save()
        return summary
    except Exception as exc:
        if current is not None:
            current.update(status="failed", error=str(exc)[:1000])
        summary.update(status="failed", error=str(exc)[:1000])
        save()
        raise
