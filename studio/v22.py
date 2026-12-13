"""Alex Facade V22 orchestration: 2511 cleanup + 2 complete designs -> single-pass 50-step Qwen 2.1 material replacement."""
import datetime
import copy
import json
import logging
import os
import random
import shutil
import uuid
from pathlib import Path

from . import prompts, workflows
from .material_review import bind_report, sync_review
from .reference_integrity import recover_sources, refresh, prepare_reference, require_bound_inputs
from . import prompts_v18 as briefs
from .direct_materials import bind_options
from .quality import evaluate_design_acceptance, evaluate_material_pass
from .storage import atomic_json, digest, reference_names

MODE = "v22-complete-elevation"
logger = logging.getLogger(__name__)

VISION_ZONE_PROMPT = (
    "Inspect this architectural elevation image. For each material family ('wood', 'acp', 'marble'), "
    "identify existing decorative finish surfaces by visual appearance, not manufacturer identity. "
    "Scan every floor left to right. Include separate narrow slats, shaded soffits, reveals, returns and repeats. "
    "Inspect wood facings on fixed gateposts separately from gate leaves. Exclude stairs and paving from facade materials. "
    "Use short spatial noun phrases for individual panels. Exclude flat paint even when it matches the timber colour. "
    "Wood: timber/grain/slats; acp key: solid colour sheet cladding with uniform pigment and panel joints; "
    "marble: veined stone/slab cladding including entry surrounds and low solid feature walls. "
    "Exclude painted plaster. The acp key denotes only the solid colour finish family. "
    "Describe all matching surfaces individually and distinguish adjacent materials. Return ONLY valid JSON with this exact schema: "
    "{\"wood\": {\"present\": true/false/null, \"confidence\": 0.0-1.0, \"surfaces\": [{\"description\": \"...\", \"bbox\": [x1,y1,x2,y2]}]}, "
    "\"acp\": {\"present\": true/false/null, \"confidence\": 0.0-1.0, \"surfaces\": [...]}, "
    "\"marble\": {\"present\": true/false/null, \"confidence\": 0.0-1.0, \"surfaces\": [...]}, "
    "\"exclude\": [\"main gate\", \"windows\", ...], "
    "\"protected_boxes\": [[x1,y1,x2,y2], ...]}. "
    "Use normalized 0..1000 coordinates for all bboxes. Set present=false and surfaces=[] if a material is absent; "
    "set present=null if uncertain. Never invent surfaces that are not visible. "
    "Protected boxes must tightly enclose actual doors, movable gate leaves, glazing, and light fixtures; "
    "exclude fixed post facings and surrounding decorative cladding from these boxes. Do not box whole entrance bays."
)

_ABSENT_PHRASES = (
    "none", "n/a", "na", "null", "absent", "not present", "not visible",
    "no wood", "no acp", "no marble", "not found", "missing",
)


def _is_negative_description(text: str) -> bool:
    if not isinstance(text, str):
        return True
    low = text.strip().lower().rstrip(".! ")
    if not low or low in {"none", "n/a", "na", "null"}:
        return True
    return any(low == p or low.startswith(p + " ") or low.startswith(p + ".")
               for p in _ABSENT_PHRASES if p not in {"na", "n/a", "none", "null"})


def resolve_material_locations(base_image_path=None, *, commercial=False, option=1, vision_analyze_fn=None):
    """Ground material placement in the actual Qwen 2511 image using a structured 4-state recognition schema.

    Returns (locations, excluded, protected_boxes, recognition_report) where each family has an explicit
    status in {'present', 'absent', 'uncertain', 'recognition_failed'}.
    """
    conservative = {
        "wood": "existing visible wooden decorative cladding only, if present",
        "acp": "existing smooth panelized non-wood and non-stone decorative cladding (ACP-like panels or metallic fascia), if present; not plain painted walls",
        "marble": "existing visible marble or stone decorative slabs, veined entry surrounds and stone-clad feature walls, if present; not painted walls",
    }

    role_for_family = {
        "wood": "primary wood",
        "acp": "primary acp",
        "marble": "marble accent",
    }

    locations = {role_for_family[f]: conservative[f] for f in ("wood", "acp", "marble")}
    excluded = []
    protected_boxes = []
    recognition_report = {
        "mode": "fallback",
        "families": {
            f: {"status": "recognition_failed", "confidence": None, "surfaces": []}
            for f in ("wood", "acp", "marble")
        },
    }

    img_path = Path(base_image_path) if base_image_path else None
    if vision_analyze_fn is None or img_path is None or not img_path.is_file():
        if img_path is not None and not img_path.is_file():
            logger.warning("Base design image missing at %s; recording recognition_failed fallback.", img_path)
        return locations, excluded, protected_boxes, recognition_report

    try:
        detected = vision_analyze_fn(img_path, VISION_ZONE_PROMPT)
        if not isinstance(detected, dict):
            raise ValueError("Vision response is not a JSON object")
    except Exception as exc:
        logger.warning("Vision zone detection failed for %s (%s); recording recognition_failed fallback.", img_path, exc)
        recognition_report["error"] = str(exc)
        return locations, excluded, protected_boxes, recognition_report

    recognition_report["mode"] = "vision"
    min_conf = float(os.getenv("STUDIO_V22_VISION_MIN_CONFIDENCE", "0.5"))

    for fam in ("wood", "acp", "marble"):
        role = role_for_family[fam]
        entry = detected.get(fam)
        if isinstance(entry, dict):
            present = entry.get("present")
            conf = entry.get("confidence")
            conf_val = float(conf) if isinstance(conf, (int, float)) and not isinstance(conf, bool) else None
            raw_surfaces = entry.get("surfaces") if isinstance(entry.get("surfaces"), list) else []
            valid_surfaces = []
            for s in raw_surfaces:
                if isinstance(s, dict):
                    desc = s.get("description")
                    desc = desc.strip() if isinstance(desc, str) else ""
                    if desc and not _is_negative_description(desc):
                        valid_surfaces.append({
                            "description": desc,
                            "bbox": s.get("bbox") if isinstance(s.get("bbox"), list) and len(s.get("bbox")) == 4 else None,
                        })

            if present is False and conf_val is not None and min_conf <= conf_val <= 1.0 and not valid_surfaces:
                recognition_report["families"][fam] = {
                    "status": "absent",
                    "confidence": conf_val,
                    "surfaces": [],
                }
                locations[role] = None
            elif present is True and valid_surfaces and (conf_val is not None and min_conf <= conf_val <= 1.0):
                recognition_report["families"][fam] = {
                    "status": "present",
                    "confidence": conf_val,
                    "surfaces": valid_surfaces,
                }
                locations[role] = "; ".join(s["description"] for s in valid_surfaces)
            else:
                recognition_report["families"][fam] = {
                    "status": "uncertain",
                    "confidence": conf_val,
                    "surfaces": valid_surfaces,
                }
                locations[role] = conservative[fam]
        else:
            # Backward-compatible guard if a legacy/flat vision response is returned
            legacy_val = detected.get(role)
            legacy_val = legacy_val.strip() if isinstance(legacy_val, str) else ""
            if legacy_val and not _is_negative_description(legacy_val):
                recognition_report["families"][fam] = {
                    "status": "present",
                    "confidence": None,
                    "surfaces": [{"description": legacy_val, "bbox": None}],
                }
                locations[role] = legacy_val
            elif legacy_val and _is_negative_description(legacy_val):
                recognition_report["families"][fam] = {
                    "status": "uncertain", "confidence": None, "surfaces": [],
                }
                locations[role] = conservative[fam]
            else:
                recognition_report["families"][fam] = {
                    "status": "uncertain",
                    "confidence": None,
                    "surfaces": [],
                }
                locations[role] = conservative[fam]

    raw_excl = detected.get("exclude")
    if isinstance(raw_excl, list):
        excluded = [str(x).strip() for x in raw_excl if str(x).strip()]
    elif isinstance(raw_excl, str) and raw_excl.strip():
        excluded = [s.strip() for s in raw_excl.split(",") if s.strip()]

    raw_boxes = detected.get("protected_boxes")
    if isinstance(raw_boxes, list):
        protected_boxes = [b for b in raw_boxes if isinstance(b, list) and len(b) == 4]

    return locations, excluded, protected_boxes, recognition_report


def _vision_runtime_analyzer(project_root):
    """Return a vision_analyze_fn backed by studio/vision_runtime.py (Qwen3-VL), or None if disabled/unavailable."""
    if os.getenv("STUDIO_R9_VISION_GROUNDING", "0") == "0":
        return None
    from .vision_runtime import invoke
    from .storage import ROOT as STUDIO_ROOT

    vl_py = Path(os.getenv("QWEN_VL_PYTHON", str(STUDIO_ROOT / ".venv-vl/bin/python")))
    if not vl_py.is_file():
        logger.warning("Qwen3-VL python not found at %s; skipping live vision grounding.", vl_py)
        return None

    def _analyze(image_path, prompt):
        result = invoke(
            project_root,
            "assess",
            {"images": [str(Path(image_path).resolve())], "prompt": prompt},
        )
        return result.get("assessment") if isinstance(result, dict) else None

    return _analyze


def architectural_prompts(cfg):
    # Even a future prompt change cannot read SKU, finish plan, reference, or placement data.
    architecture = {k: cfg[k] for k in ("building_type","subtype","theme","palette","finish","lighting_mode")
                    if k in cfg}
    return {str(i): briefs.v22_design_prompt(architecture, i) for i in (1, 2)}


def configure_v22(root, cfg):
    from .v18 import seed_for

    design_steps = int(os.getenv("QWEN2511_DESIGN_STEPS", "70"))
    if not 20 <= design_steps <= 100:
        raise ValueError("QWEN2511_DESIGN_STEPS must be between 20 and 100")
    material_steps = int(os.getenv("QWEN21_MATERIAL_STEPS", "50"))
    if not 10 <= material_steps <= 100:
        raise ValueError("QWEN21_MATERIAL_STEPS must be between 10 and 100")

    cfg.update(
        version=22,
        business_name="",
        generation_mode=MODE,
        design_prompt_revision="r16-architecture",
        material_prompt_revision="r16-automatic",
        cleanup_prompt=prompts.V22_CLEANUP,
        design_batch_size=1,
        sampling={
            "cleanup_steps": 25,
            "design_steps": design_steps,
            "material_steps": material_steps,
            "qwen2511_precision": "bf16",
            "qwen21_precision": "bf16",
            "cleanup_precision": "bf16",
            "design_precision": "bf16",
            "material_cfg": 1.0,
            "material_cache": "off",
        },
        material_policy="single-pass-assigned-products-no-sam",
        quality_checks="v22-material-qc",
        facade_balance="Paint and plaster define the building; wood, solid colour and marble finishes replace designated finish zones in one 50-step pass.",
        product_selection={"mode": cfg["product_selection"]["mode"], "strategy": "one-wood-one-acp-one-marble"},
        execution_policy="independent-sequential",
        automatic_material_reports=False,
        material_estimator=False,
        material_revision=1,
        material_status="pending",
        model_manifest=json.loads((Path(__file__).resolve().parents[1] / "models.json").read_text()),
        model_ids={"cleanup_design": "Qwen/Qwen-Image-Edit-2511", "product_replacement": "Qwen/Qwen-Image-2.1"},
    )
    cfg.pop("design_prompt", None)
    cfg.pop("material_prompts", None)
    cfg["catalogue"] = {}
    for kind in ("wood", "marble", "acp"):
        cfg["catalogue"][kind] = [
            {**product, "reference": name, "reference_sha256": digest(root / name)}
            for product, name in zip(cfg[kind], reference_names(cfg, kind))
        ]
    for opt_key, groups in cfg.get("material_options", {}).items():
        for fam in ("wood", "acp", "marble"):
            if fam in groups and isinstance(groups[fam], list):
                groups[fam] = groups[fam][:1]
    cfg["direct_material_options"] = bind_options(cfg["material_options"], cfg["catalogue"])
    apply_custom_sku_selection(root, cfg, cfg.get("user_selected_skus") or {})
    from .facade import finish_plan
    cfg["lighting_mode"] = os.environ.get("STUDIO_V22_LIGHTING","daylight").strip().lower() or "daylight"
    if cfg["lighting_mode"] not in briefs.LIGHTING:
        raise ValueError("STUDIO_V22_LIGHTING must be daylight or soft-dusk")
    cfg["design_prompts"] = architectural_prompts(cfg)
    cfg["finish_plan"] = {str(i): finish_plan(root,cfg,i) for i in (1,2)}

    inventory = Path(os.getenv("DATA_DIR", "/workspace/elevation-data")) / "models/studio_model_inventory.json"
    cfg["checkpoint_identity"] = (
        json.loads(inventory.read_text())
        if inventory.is_file()
        else {"status": "Run setup.sh to record installed checkpoint checksums"}
    )
    revisions = Path(os.getenv("DATA_DIR", "/workspace/elevation-data")) / "installed-revisions.txt"
    if revisions.is_file():
        (root / "state").mkdir(exist_ok=True)
        shutil.copy2(revisions, root / "state/installed-revisions.txt")

    atomic_json(root / "project.json", cfg)
    for key in ("cleanup", "design_1", "design_2", "option_1", "option_2"):
        seed_for(cfg, key, root)
    atomic_json(root / "resolved_design_prompts.json", cfg["design_prompts"])


def build_material_placement_plan(root, cfg, option, *, base_image_path=None, vision_analyze_fn=None):
    """Vision-grounded architectural placement plan without SAM/SAM2."""
    rows = cfg.get("direct_material_options", {}).get(str(option), [])
    commercial = cfg.get("building_type") in (
        "commercial", "mixed-use", "hospitality", "healthcare", "institutional", "industrial"
    )
    locations, vision_excluded, protected_boxes, recognition_report = resolve_material_locations(
        base_image_path=base_image_path,
        commercial=commercial,
        option=option,
        vision_analyze_fn=vision_analyze_fn,
    )

    assignments = []
    unassigned = []
    seen_references = set()
    seen_families = set()
    for row in rows:
        family = row["family"]
        if family in seen_families or "secondary" in str(row.get("role", "")).lower():
            unassigned.append({"family": family, "product_id": row["id"],
                               "product_name": row["name"],
                               "reason": "V22 supports one primary SKU per family; secondary or duplicate family row"})
            continue
        role = row.get("role") or ("marble accent" if family == "marble" else f"primary {family}")
        ref_rel = row.get("reference")
        ref_path = root / ref_rel if ref_rel else None
        if not ref_rel or not ref_path.is_file() or ref_path.is_symlink():
            logger.warning(
                "Skipping %s (%s): missing or invalid reference image %s",
                family, row.get("id", "unknown"), ref_rel,
            )
            unassigned.append({
                "role": role,
                "family": family,
                "product_id": row["id"],
                "product_name": row["name"],
                "reason": "Missing or invalid product reference image file; excluded from Qwen 2.1 inputs and quotation",
            })
            continue
        if ref_rel in seen_references:
            logger.warning(
                "Skipping %s (%s): duplicate reference image %s",
                family, row.get("id", "unknown"), ref_rel,
            )
            unassigned.append({
                "role": role,
                "family": family,
                "product_id": row["id"],
                "product_name": row["name"],
                "reason": "Duplicate reference image path; excluded to avoid duplicate encoder input",
            })
            continue
        fam_status = recognition_report["families"].get(family, {}).get("status", "recognition_failed")
        # R4: recognition is advisory, never a veto on a valid selected SKU.
        # Even legacy deployments with ABSENT_MATERIAL_POLICY=skip retain the reference.
        if fam_status != "present":
            logger.warning("Retaining selected %s (%s): recognition=%s; using the selected finish plan.",
                           family, row.get("id"), fam_status)
        resolved_loc = locations.get(role) if fam_status == "present" else None
        if not resolved_loc:
            resolved_loc = briefs.FINISH_TARGETS[family] + " where present"

        # Mark family as processed ONLY after reference validation succeeds.
        seen_families.add(family)
        seen_references.add(ref_rel)
        assignments.append({
            "role": role,
            "family": family,
            "product_id": row["id"],
            "product_name": row["name"],
            "reference": ref_rel,
            "architectural_location": resolved_loc,
            "recognition_status": fam_status,
            "finish_target": briefs.FINISH_TARGETS.get(family),
            "review_regions": [s["bbox"] for s in recognition_report["families"][family].get("surfaces",[])
                               if s.get("bbox")][:64] if fam_status=="present" else [],
            "location_source": "vision" if fam_status == "present" and locations.get(role) else "conditional_fallback",
        })

    for item in assignments:
        if item["family"] == "wood" and item["location_source"] != "vision":
            from .facade import wood_positions
            positions = wood_positions(base_image_path)
            if positions:
                item["inspect_grain"] = positions

    order_env = os.getenv("STUDIO_V22_MATERIAL_ORDER", "wood,acp,marble")
    family_order = [f.strip().lower() for f in order_env.split(",") if f.strip()]
    order_rank = {fam: idx for idx, fam in enumerate(family_order)}
    assignments.sort(key=lambda item: order_rank.get(item.get("family", "").lower(), 99))

    protected_regions = [
        "main gate", "entrance_door", "windows", "glass",
        "balcony_railings", "led_strips", "downlights", "wall_lights",
        "soffit geometry and light fixtures (not assigned cladding finishes)",
    ]
    for item in vision_excluded:
        if item not in protected_regions and item.strip().lower() not in {"soffit", "soffits", "ground_floor_completion", "ground floor"}:
            protected_regions.append(item)

    return {
        "option": option,
        "segmentation_method": "vision-grounded-no-sam" if vision_analyze_fn else "architectural-reasoning-no-sam",
        "building_type": cfg.get("building_type"),
        "subtype": cfg.get("subtype"),
        "assignments": assignments,
        "selected_products": [{"family": r["family"], "product_id": r["id"], "reference": r.get("reference")} for r in rows],
        "recognition_policy": "retain_valid_selected_references",
        "unassigned": unassigned,
        "preserved_paint_plaster": "Existing exterior paint and plaster on all unassigned wall surfaces",
        "protected_regions": protected_regions,
        "protected_boxes": protected_boxes,
        "vision_recognition": recognition_report,
    }


def restore_outputs(paths, backups):
    errors = []
    for path in paths:
        try:
            backup = backups.get(path)
            if backup is None:
                path.unlink(missing_ok=True)
            elif not path.is_file() or digest(path) != digest(backup):
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".restore")
                shutil.copy2(backup, temp)
                temp.replace(path)
        except OSError:
            errors.append(path.name)
    return errors


def apply_materials_for_option(p, option, *, fixed_seed=None, frozen_plan=None):
    """Archive stale output and roll back if a new execution fails."""
    root = p.project
    state_path = p.state / f"option_{option}.json"
    archive = None
    paths = []
    if state_path.is_file():
        state = json.loads(state_path.read_text())
        if state.get("status") == "COMPLETED":
            archive = root / "material_attempts" / (f"superseded_{option}_" + uuid.uuid4().hex)
            archive.mkdir(parents=True)
            paths = [Path(rel) for rel in (f"option_{option}.png", f"final_option_{option}.png", f"model/option_{option}.png", f"state/option_{option}.json", f"state/option_{option}_workflow.json", f"quality_option_{option}.json", f"material_inputs_{option}.json", f"material_placement_{option}.json", f"raw_material_option_{option}.png")]
            for rel in paths:
                if (root / rel).is_file():
                    dest = archive / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(root / rel, dest)
    try:
        for rel in paths:
            (root / rel).unlink(missing_ok=True)
        result = _apply_materials_for_option(p, option, fixed_seed=fixed_seed, frozen_plan=frozen_plan)
        bind_report(root, option)
        return result
    except (Exception, KeyboardInterrupt, SystemExit):
        if archive is not None:
            backups = {root / rel: archive / rel for rel in paths if (archive / rel).is_file()}
            errors = restore_outputs([root / rel for rel in paths], backups)
            if errors:
                raise RuntimeError(f"Restore incomplete for {errors}. Backup retained at {archive.name}")
        raise


def _apply_materials_for_option(p, option, *, fixed_seed=None, frozen_plan=None):
    """Run ONE 50-step Qwen 2.1 material-replacement pass for one approved 2511 design."""
    from .v18 import aliases, progress, record as v18_record, seed_for

    root, cfg = p.project, p.config
    base_design = root / f"design_{option}.png"
    base_model = p.model_image(f"design_{option}.png")
    if not base_design.is_file() or not base_model.is_file():
        raise RuntimeError(f"Approved 2511 design_{option}.png is missing; cannot apply materials")

    acceptance_file = p.state / f"design_{option}_acceptance.json"
    if acceptance_file.is_file():
        acc = json.loads(acceptance_file.read_text())
        if acc.get("status") == "FAILED":
            raise RuntimeError(
                f"Design {option} failed acceptance ({'; '.join(acc.get('defects', []))}); fix or retry design before applying materials"
            )

    if frozen_plan is None:
        refresh(root, cfg, [option])
        vision_fn = _vision_runtime_analyzer(root)
        plan = build_material_placement_plan(root, cfg, option, base_image_path=base_design, vision_analyze_fn=vision_fn)
    else:
        plan = frozen_plan
    atomic_json(root / f"material_placement_{option}.json", plan)
    assignments = plan["assignments"]
    selected_rows = cfg.get("direct_material_options", {}).get(str(option), [])
    selected_families = {r["family"] for r in selected_rows if "secondary" not in str(r.get("role", "")).lower()}
    missing_families = selected_families - {a["family"] for a in assignments}
    if missing_families:
        raise RuntimeError(f"Missing valid selected reference for option {option}: {', '.join(sorted(missing_families))}. See material_placement_{option}.json")

    from .material_contract import settings, request_identity, fingerprint, validate_reference
    resolved = settings(cfg)
    steps = resolved["steps"]
    rev = cfg.get("option_revisions", {}).get(str(option), cfg.get("material_revision", 1))
    explicit = cfg.setdefault("explicit_material_seeds", {})
    if fixed_seed is None:
        explicit.pop(str(option), None)
    else:
        explicit[str(option)] = int(fixed_seed)
    seed_key = f"option_{option}" if rev == 1 else f"option_{option}_r{rev}"
    env_seed = os.getenv("STUDIO_V22_FIXED_SEED")
    if fixed_seed is not None:
        seed = int(fixed_seed)
    elif env_seed is not None and env_seed.strip():
        seed = int(env_seed)
    else:
        seed = seed_for(cfg, seed_key, root)

    for item in assignments:
        validate_reference(root / item["reference"])
    request = request_identity(root, cfg, option)
    require_bound_inputs(selected_rows, request)
    request_fp = fingerprint(request)
    state_path = p.state / f"option_{option}.json"
    mapping = cfg.get("surface_maps", {}).get(str(option))
    if mapping is not None:
        from .regional_render import publish_projection
        return publish_projection(p, option, mapping, assignments, request, request_fp, plan)
    if not assignments and resolved["unselected_action"] == "preserve":
        attempt = root / "material_attempts" / (f"option_{option}_" + uuid.uuid4().hex)
        attempt.mkdir(parents=True)
        target = root / f"option_{option}.png"
        raw = p.model_image(target.name)
        raw.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(base_model, raw)
        if raw != target:
            shutil.copy2(base_design, target)
        shutil.copy2(target, attempt / "final_output.png")
        shutil.copy2(base_model, attempt / "base_model.png")
        shutil.copy2(target, root / f"raw_material_option_{option}.png")
        metadata = {"status": "no_op", "reason": "No selected material references; preserved the 2511 design", "request": request, "material_request_fingerprint": request_fp,
                    "products": [], "requested_skus": [], "conditioned_skus": [], "verified_skus": [], "uploaded_references": [], "placement_plan": plan, "attempt_directory": str(attempt.relative_to(root)), "steps": 0, "seed": seed, "cfg": resolved["cfg"], "model": "none"}
        atomic_json(attempt / "inputs.json", metadata)
        atomic_json(root / f"material_inputs_{option}.json", metadata)
        atomic_json(root / f"quality_option_{option}.json", {"review_status": "PASSED", "warnings": [], "qc": {"status": "NO_OP"}, "sku_verification": "not_applicable"})
        atomic_json(state_path, {"status": "COMPLETED", "sha256": digest(raw), "export_sha256": digest(target), "material_request_fingerprint": request_fp, "review_status": "PASSED", "matches_base_design": True, "execution": {"status": "NO_OP"}})
        aliases(p, target.name, f"final_option_{option}.png")
        cfg.setdefault("option_sources", {})[str(option)] = f"design_{option}"
        atomic_json(root / "project.json", cfg)
        return "PASSED", []
    progress(p, f"Materials {option}/2 · Qwen 2.1 BF16 · single {steps}-step pass ({len(assignments)} assigned SKUs)")
    attempt_dir = root / "material_attempts" / f"option_{option}_{uuid.uuid4().hex}"
    attempt_dir.mkdir(parents=True, exist_ok=True)
    source_paths = [base_model] + [root / item["reference"] for item in assignments]
    snapshots = []
    for index, path in enumerate(source_paths, 1):
        snapshot = attempt_dir / f"input_{index}.png"
        shutil.copy2(path, snapshot)
        snapshots.append(snapshot)
    if digest(snapshots[0]) != request["model_base"]:
        raise ValueError("Base changed while preparing inputs")
    for item, snap in zip(assignments, snapshots[1:]):
        if not any(r["family"]==item["family"] and r["id"]==item["product_id"] and r["sha256"]==digest(snap)
                   for r in request["references"]):
            raise ValueError("Material changed while preparing inputs")
    source_upload = p.backend.upload(snapshots[0])
    ref_uploads = [p.backend.upload(path) for path in snapshots[1:]]
    unselected_policy = os.getenv("STUDIO_UNSELECTED_MATERIAL_ACTION", "preserve")
    prompt = briefs.v22_single_pass_material_prompt(
        assignments,
        unselected_action=unselected_policy,
        protected_regions=plan.get("protected_regions"),
    )

    # Dynamic token indexing: <image1> = base design, <image2..N> = assigned SKUs
    for idx, item in enumerate(assignments, 2):
        item["image_token"] = f"<image{idx}>"

    use_source_latent = os.getenv("STUDIO_V22_USE_SOURCE_LATENT", "0") == "1"
    source_denoise = float(os.getenv("STUDIO_V22_SOURCE_DENOISE", "0.85"))
    material_cfg = resolved["cfg"]
    if not 1.0 <= material_cfg <= 5.0:
        raise ValueError("STUDIO_R9_MATERIAL_CFG must be between 1 and 5")
    negative_prompt = "" if material_cfg == 1.0 else os.getenv("STUDIO_R9_MATERIAL_NEGATIVE", "")
    if material_cfg > 1.0 and not negative_prompt:
        negative_prompt = briefs.V22_MATERIAL_NEGATIVE

    kv_cache_device = os.getenv("STUDIO_V22_KV_CACHE_DEVICE", "off")
    kv_cache_dtype = os.getenv("STUDIO_V22_KV_CACHE_DTYPE", "default")
    shift_mode = os.getenv("STUDIO_V22_SHIFT_MODE", "fixed")
    from PIL import Image
    with Image.open(base_model) as source_canvas:
        working_w, working_h = source_canvas.size
    shift_mu = workflows.qwen21_dynamic_shift(working_w, working_h) if shift_mode == "dynamic" else 0.69

    graph = workflows.v22_material_pass_graph(
        source_upload,
        ref_uploads,
        prompt,
        seed,
        f"studio/{root.name}/option_{option}",
        steps=steps,
        cfg=material_cfg,
        negative_prompt=negative_prompt,
        use_source_latent=use_source_latent,
        source_denoise=source_denoise,
        cache_device=kv_cache_device,
        cache_dtype=kv_cache_dtype,
        shift_mode=shift_mode, canvas_size=(working_w, working_h),
    )
    # Capture graph inputs before GPU submission, including actual uploaded bytes' identities.
    # Persist each attempt separately so rollback of a failed regeneration cannot erase it.
    def input_meta(path, upload, index):
        snapshot = snapshots[index - 1]
        with Image.open(snapshot) as im:
            size = list(im.size)
            im.verify()
        link = graph["7"]["inputs"][f"images.image_{index}"]
        actual_upload = graph[link[0]]["inputs"]["image"]
        if actual_upload != upload:
            raise RuntimeError(f"Material graph reference mismatch at image{index}")
        return {"token": f"<image{index}>", "upload_name": actual_upload,
                "path": str(path.relative_to(root)), "snapshot": snapshot.name, "size": size, "sha256": digest(snapshot)}
    ref_manifest = [input_meta(base_model, source_upload, 1)]
    for index, (item, upload) in enumerate(zip(assignments, ref_uploads), 2):
        ref_manifest.append({**input_meta(root / item["reference"], upload, index),
                             "family": item["family"], "product_id": item["product_id"],
                             "recognition_status": item["recognition_status"]})
    manifest = {"status": "prepared", "option": option, "seed": seed, "cfg": material_cfg,
                "steps": steps, "placement_plan": plan, "uploaded_references": ref_manifest,
                "selected_products": plan["selected_products"], "unassigned": plan["unassigned"],
                "prompt": prompt, "negative_prompt": negative_prompt,
                "verification_status": "not_verified", "request": request, "material_request_fingerprint": request_fp}
    atomic_json(attempt_dir / "inputs.json", manifest)
    atomic_json(attempt_dir / "workflow.json", graph)
    logger.info("Option %s Qwen material inputs: %s", option,
                [(r.get("family", "building"), r.get("product_id"), r["size"]) for r in ref_manifest])
    try:
        p.execute(graph, f"option_{option}.png")
    except Exception as exc:
        atomic_json(attempt_dir / "inputs.json", {**manifest, "status": "execution_failed", "error": str(exc)})
        raise
    sampler_inputs = graph["9"]["inputs"]
    seed = sampler_inputs.get("noise_seed", sampler_inputs.get("seed", seed))
    if seed != request.get("seed"):
        # Inference recovery can replace the sampler seed during execute().
        request = {**request, "seed": seed}
        request_fp = fingerprint(request)
        manifest.update(request=request, material_request_fingerprint=request_fp)
    atomic_json(attempt_dir / "workflow.json", graph)
    atomic_json(attempt_dir / "inputs.json", {**manifest, "status": "generation_completed", "seed": seed})

    target = root / f"option_{option}.png"
    shutil.copy2(target, root / f"raw_material_option_{option}.png")
    shutil.copy2(p.model_image(target.name), attempt_dir / "raw_model_output.png")
    shutil.copy2(target, attempt_dir / "raw_export.png")
    protected_restoration = {"protected_pixels_restored": 0, "enforced": False}
    if os.getenv("STUDIO_R9_ENFORCE_PROTECTED", "0") != "0":
        p_boxes = plan.get("protected_boxes") or []
        p_mask = root / f"protected_mask_{option}.png"
        if p_boxes or p_mask.is_file():
            from .localization import restore_protected_regions
            protected_restoration = restore_protected_regions(
                base_design,
                target,
                target,
                protected_boxes=p_boxes,
                protected_mask_path=p_mask if p_mask.is_file() else None,
            )
    # Recognition is advisory; an absent/unknown destination does not prove a no-op is defective.
    qc = evaluate_material_pass(base_design, target, base_design, f"option_{option}", require_change=any(a.get("recognition_status") == "present" for a in assignments))
    shutil.copy2(target, attempt_dir / "final_output.png")
    if qc["review_status"] == "FAILED":
        # A visually poor but decodable image is a diagnostic, not an execution failure.
        qc["original_review_status"] = "FAILED"
        qc["warnings"] = list(qc.get("warnings", [])) + list(qc.get("defects", []))
        qc["review_status"] = "REVIEW_REQUIRED"

    if any(a["family"] == "wood" for a in assignments):
        from .facade import screen_wood
        boxes = screen_wood(base_design, target)
        qc["wood_review_boxes"] = boxes
        qc["wood_review_sha256"] = digest(target)
        if boxes:
            qc["review_status"] = "REVIEW_REQUIRED"
            qc["warnings"] = list(qc.get("warnings", [])) + [
                f"Check {len(boxes)} area(s) of unchanged wood-like texture against the base design."]
    from .finish_review import add_finish_review
    add_finish_review(qc, base_design, target, assignments, snapshots[1:])
    atomic_json(attempt_dir / "quality.json", qc)
    aliases(p, f"option_{option}.png", f"final_option_{option}.png")
    review_status = qc["review_status"]
    warnings = qc.get("warnings", [])

    requested_skus = [
        {
            "id": item["product_id"],
            "name": item["product_name"],
            "family": item["family"],
            "role": item["role"],
            "image_token": item["image_token"],
            "architectural_location": item["architectural_location"],
            "verification_status": "unverified",
        }
        for item in assignments
    ]
    verified_skus = []

    v18_record(
        p,
        f"option_{option}",
        target,
        material_revision=rev,
        material_request_fingerprint=request_fp,
        delivery_status="unverified_candidate",
        review_status=review_status,
        material_change={"status": "review_needed" if review_status == "REVIEW_REQUIRED" else "change_detected",
                         "warning": " ".join(warnings)},
        requested_skus=requested_skus,
        verified_skus=verified_skus,
        applied_skus=verified_skus,
        unassigned_skus=plan["unassigned"],
    )
    atomic_json(root / f"quality_option_{option}.json", {
        "option": option,
        "material_revision": rev,
        "review_status": review_status,
        "warnings": warnings,
        "qc": qc,
        "protected_restoration": protected_restoration,
        "sku_verification": "unverified",
        "passes": [qc],
        "automatic_review_only": True,
    })
    atomic_json(root / f"material_inputs_{option}.json", {
        "material_revision": rev,
        "material_request_fingerprint": request_fp,
        "delivery_status": "unverified_candidate",
        "products": requested_skus,
        "selected_products": plan["selected_products"],
        "conditioned_skus": requested_skus,
        "uploaded_references": ref_manifest,
        "attempt_directory": str(attempt_dir.relative_to(root)),
        "requested_skus": requested_skus,
        "verified_skus": verified_skus,
        "unassigned": plan["unassigned"],
        "placement_plan": plan,
        "prompt": prompt,
        "negative_prompt": negative_prompt,
        "cfg": material_cfg,
        "use_source_latent": use_source_latent,
        "source_denoise": source_denoise if use_source_latent else 1.0,
        "kv_cache_device": kv_cache_device,
        "kv_cache_dtype": kv_cache_dtype,
        "shift_mode": shift_mode,
        "shift_mu": shift_mu,
        "material_order": [item["family"] for item in assignments],
        "reference_order": [f"design_{option}.png"] + [item["reference"] for item in assignments],
        "seed": seed,
        "steps": steps,
        "model": "Qwen/Qwen-Image-2.1",
        "precision": "bf16",
    })
    cfg.setdefault("option_sources", {})[str(option)] = f"design_{option}"
    atomic_json(root / "project.json", cfg)
    return review_status, warnings


def _freeze_material_plans(root, cfg, options):
    options = tuple(options)
    observations = {}
    if all(str(i) in cfg.get("surface_maps",{}) for i in options):
        return {i:build_material_placement_plan(root,cfg,i) for i in options}
    if _vision_runtime_analyzer(root) is not None:
        try:
            from .vision_runtime import invoke
            checks = [{"images": [str((root / f"design_{opt}.png").resolve())],
                       "prompt": VISION_ZONE_PROMPT} for opt in options]
            answers = invoke(root, "assess_batch", {"checks": checks})["assessments"]
            if len(answers) != len(options):
                raise ValueError("Incomplete vision batch")
            observations = dict(zip(options, answers))
        except Exception as exc:
            logger.warning("Material grounding batch failed; using conservative fallback: %s", exc)
    plans = {}
    for opt in options:
        answer = observations.get(opt)
        frozen = (lambda path, prompt, result=answer: result) if isinstance(answer, dict) else None
        plans[opt] = build_material_placement_plan(root, cfg, opt,
            base_image_path=root / f"design_{opt}.png", vision_analyze_fn=frozen)
    return plans


def prepare_v22(p):
    """Run V22 pipeline: 2511 Cleanup (25) -> 2 Independent 2511 Designs (70) -> Single 50-step Qwen 2.1 pass per design."""
    from .v18 import aliases, progress, seed_for

    root, cfg = p.project, p.config
    recover_sources(root, cfg)
    # Migrate only on an explicit run. Keep saved 2511 outputs and completed edits.
    # A former guided job can have one already projected sibling. Do not overwrite it.
    if cfg.get("guided"):
        from .material_review import valid_outputs, read_record
        from .storage import saved_design_files
        if cfg.get("blocked_designs"):
            raise RuntimeError("A base design failed review. Generate a fresh pair.")
        if (len(saved_design_files(root)) == 2 and all(
                read_record(p.state / f"design_{i}_acceptance.json").get("status") == "PASSED"
                for i in (1, 2))):
            for i in (1, 2):
                model = p.model_image(f"design_{i}.png")
                if (model.is_symlink() or not model.is_file() or digest(model) !=
                        read_record(p.state / f"design_{i}.json").get("sha256")):
                    raise RuntimeError("Saved design changed. Generate a fresh pair.")
            todo = [i for i in (1, 2) if not valid_outputs(root, cfg, i)]
            if todo:
                return regenerate_materials(p, option=todo[0] if len(todo)==1 else None)
            cfg.pop("guided",None)
            sync_review(root, cfg)
            cfg["status"] = "AWAITING_SELECTION"
            atomic_json(root / "project.json", cfg)
            return
        cfg.pop("guided",None)
    if cfg.get("design_prompt_revision") != "r16-architecture":
        # Never replace the instructions of a submitted or completed design on resume.
        for key, prompt in architectural_prompts(cfg).items():
            if not (p.state / f"design_{key}.json").exists() and not (root / f"design_{key}.png").exists():
                cfg["design_prompts"][key] = prompt
        atomic_json(root / "resolved_design_prompts.json", cfg["design_prompts"])
        atomic_json(root / "project.json", cfg)
    cfg["blocked_designs"] = {}
    cfg["cleanup_requires_refresh"] = False

    if all(p.verified_option(i) for i in (1, 2)):
        for i in (1, 2):
            aliases(p, f"option_{i}.png", f"final_option_{i}.png")
        sync_review(root, cfg)
        atomic_json(root / "project.json", cfg)
        return

    cfg["quality_warnings"] = []
    old = getattr(p.backend, "release_between_jobs", True)
    p.backend.release_between_jobs = False
    try:
        # 1. Cleanup
        if not p.reuse_cleanup():
            progress(p, "Cleanup · Qwen Edit 2511 BF16 · 25 steps")
            image = p.backend.upload(root / "working.png")
            graph = workflows.v18_edit_graph(
                image,
                cfg["cleanup_prompt"],
                seed_for(cfg, "cleanup", root),
                *cfg["working_size"],
                f"studio/{root.name}/cleaned",
                cleanup=True,
                precision="bf16",
            )
            p.execute(graph, "cleaned.png")
        aliases(p, "cleaned.png", "cleaned_building.png")

        # 2. Two independent 2511 complete elevation designs
        cleaned_upload = p.backend.upload(p.model_image("cleaned.png"))
        for option in (1, 2):
            name = f"design_{option}"
            if not p.reuse_saved(name + ".png"):
                steps = cfg["sampling"]["design_steps"]
                progress(p, f"Design {option}/2 · Qwen Edit 2511 BF16 · {steps} steps")
                graph = workflows.v18_edit_graph(
                    cleaned_upload,
                    cfg["design_prompts"][str(option)],
                    seed_for(cfg, name, root),
                    *cfg["working_size"],
                    f"studio/{root.name}/{name}",
                    precision="bf16",
                    steps=steps,
                )
                from .prompts_v18 import COMPLETE_DESIGN_NEGATIVE
                graph["7"]["inputs"]["prompt"] = COMPLETE_DESIGN_NEGATIVE
                p.execute(graph, name + ".png")
            aliases(p, name + ".png", f"design_option_{option}.png")

        # 3. Design acceptance
        for option in (1, 2):
            sibling = root / "design_1.png" if option == 2 else None
            acc = evaluate_design_acceptance(root / "cleaned.png", root / f"design_{option}.png", option, sibling)
            atomic_json(p.state / f"design_{option}_acceptance.json", acc)
            if acc["status"] == "FAILED":
                cfg.setdefault("blocked_designs", {})[str(option)] = acc
                cfg.setdefault("quality_warnings", []).append(
                    f"Design {option} failed acceptance: {'; '.join(acc['defects'])}"
                )
        atomic_json(root / "project.json", cfg)
        if cfg.get("blocked_designs"):
            raise RuntimeError(
                "One or more 2511 designs failed acceptance checks before material application: "
                + "; ".join(cfg["quality_warnings"])
            )

        p.backend.release()

        # 4. Single-pass 50-step Qwen 2.1 material replacement per design
        cfg["material_status"] = "in_progress"
        atomic_json(root / "project.json", cfg)
        pending = [opt for opt in (1, 2) if not p.verified_option(opt)]
        refresh(root, cfg, pending)
        frozen_plans = _freeze_material_plans(root, cfg, pending)
        for option in (1, 2):
            if option in frozen_plans:
                apply_materials_for_option(p, option, frozen_plan=frozen_plans[option])
            aliases(p, f"option_{option}.png", f"final_option_{option}.png")

        sync_review(root, cfg, attempt="completed")
        cfg["status"] = "AWAITING_SELECTION"
        atomic_json(root / "project.json", cfg)
    except Exception:
        if cfg.get("material_status") == "in_progress":
            sync_review(root, cfg, attempt="failed")
            if not all((root / f"option_{i}.png").is_file() for i in (1, 2)):
                cfg["material_status"] = "failed"
            atomic_json(root / "project.json", cfg)
        raise
    finally:
        p.backend.release_between_jobs = old
        p.backend.release_after_job()


def regenerate_materials(p, option=None, selected_skus=None, *, fixed_seed=None, renormalize_references=True, surface_map=None):
    """Regenerate Qwen 2.1 materials only (50 steps), preserving original, cleaned, and 2511 design_1/design_2."""
    from .v18 import aliases

    root, cfg = p.project, p.config
    original_cfg = copy.deepcopy(cfg)
    cfg = copy.deepcopy(cfg)
    cfg.pop("guided", None)
    recover_sources(root, cfg)
    if not (root / "cleaned.png").is_file() or not (root / "design_1.png").is_file() or not (root / "design_2.png").is_file():
        raise ValueError("Cleaned and 2511 design images must exist before regenerating materials")

    from .storage import saved_design_files
    from .material_review import read_record
    if len(saved_design_files(root)) != 2:
        raise ValueError("Saved design changed. Generate a fresh pair.")
    for i in (1, 2):
        model = p.model_image(f"design_{i}.png")
        if (model.is_symlink() or not model.is_file() or
                digest(model) != read_record(p.state / f"design_{i}.json").get("sha256")):
            raise ValueError("Saved model design changed. Generate a fresh pair.")
    if selected_skus is not None:
        if option in (1, 2) and not any(k in selected_skus for k in ("1", "2")):
            selected_skus = {str(option): selected_skus}
        specs = (selected_skus if any(k in selected_skus for k in ("1", "2"))
                 else {"1": selected_skus, "2": selected_skus})
        if option in (1, 2) and set(specs) - {str(option)}:
            raise ValueError("SKU selection targets an option not being regenerated")
        merged = {}
        aliases_by_family = {"wood": ("primary_wood", "wood"),
                             "acp": ("primary_acp", "solid", "acp"),
                             "marble": ("marble", "primary_marble")}
        for opt, spec in specs.items():
            allowed = {key for keys in aliases_by_family.values() for key in keys}
            if (opt not in ("1","2") or not isinstance(spec,dict) or set(spec)-allowed
                    or any(len(set(keys).intersection(spec))>1 for keys in aliases_by_family.values())):
                raise ValueError("Choose one product per finish")
            prior = {r["family"]: r["id"] for r in cfg.get("direct_material_options", {}).get(opt, [])
                     if "secondary" not in str(r.get("role", "")).lower()}
            merged[opt] = {fam: next((spec[k] for k in keys if k in spec), prior.get(fam))
                           for fam, keys in aliases_by_family.items()}
        selected_skus = merged
        apply_custom_sku_selection(root, cfg, selected_skus, selection_revision=cfg.get("material_revision", 1) + 1)
        if any(k in selected_skus for k in ("1", "2")):
            old_spec = original_cfg.get("user_selected_skus") or {}
            policies = copy.deepcopy(old_spec if any(k in old_spec for k in ("1", "2")) else {"1":old_spec,"2":old_spec})
            policies.update(selected_skus)
            cfg["user_selected_skus"] = policies
        else:
            cfg["user_selected_skus"] = selected_skus
    options = (option,) if option in (1, 2) else (1, 2)
    if surface_map is not None and (option not in (1, 2) or not isinstance(surface_map, dict)):
        raise ValueError("A surface map requires one target design")
    revisions = cfg.setdefault("option_revisions", {str(i): cfg.get("material_revision", 1) for i in (1, 2)})
    maps = cfg.setdefault("surface_maps", {})
    for opt in options:
        revisions[str(opt)] = cfg.get("material_revision", 1) + 1
        if surface_map is None:
            maps.pop(str(opt), None)
        else:
            maps[str(opt)] = surface_map
    # Never allow a cache hit to override a pinned source.
    if renormalize_references:
        refresh(root, cfg, options)
    from .facade import finish_plan
    for opt in options:
        cfg.setdefault("finish_plan", {})[str(opt)] = finish_plan(root, cfg, opt)
    cfg["material_prompt_revision"] = "r16-automatic"
    backup_dir = root / "previous_materials" / (
        datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    )
    backup_dir.mkdir(parents=True, exist_ok=True)

    # Finish the backup before changing any live file. Keep the old ZIP for rollback only.
    backed_up = []
    tracked_paths = [root / "images.zip", p.state / "images_export.json"]
    for src in tracked_paths:
        if src.is_file():
            dst = backup_dir / src.relative_to(root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            backed_up.append((src, dst))
    for opt in options:
        for rel in (
            f"option_{opt}.png",
            f"final_option_{opt}.png",
            f"model/option_{opt}.png",
            f"quality_option_{opt}.json",
            f"material_inputs_{opt}.json",
            f"material_placement_{opt}.json",
            f"raw_material_option_{opt}.png",
            f"state/option_{opt}.json",
            f"state/option_{opt}_workflow.json",
        ):
            src = root / rel
            tracked_paths.append(src)
            if src.is_file():
                dst = backup_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                backed_up.append((src, dst))

    cfg["material_revision"] = cfg.get("material_revision", 1) + 1
    cfg["material_status"] = "in_progress"
    cfg["quality_warnings"] = []
    cfg["stale_downstream"] = {
        "video": bool(cfg.get("video") or (root / "showcase.mp4").is_file() or (root / "showcase_combined.mp4").is_file()),
        "reports": any((root / f"materials_{i}.json").is_file() for i in (1, 2)),
    }
    needs_inference = surface_map is None and any(cfg["direct_material_options"].get(str(i)) for i in options)
    old = getattr(p.backend, "release_between_jobs", True)
    p.backend.release_between_jobs = False
    try:
        p.config.clear()
        p.config.update(cfg)
        cfg = p.config
        atomic_json(root / "project.json", cfg)
        for src in tracked_paths:
            src.unlink(missing_ok=True)
        if needs_inference:
            p.backend.release()
        frozen_plans = _freeze_material_plans(root, cfg, options)
        for opt in options:
            apply_materials_for_option(p, opt, fixed_seed=fixed_seed, frozen_plan=frozen_plans[opt])
            aliases(p, f"option_{opt}.png", f"final_option_{opt}.png")
        sync_review(root, cfg, attempt="completed")
        cfg["status"] = "AWAITING_SELECTION"
        atomic_json(root / "project.json", cfg)
    except (Exception, KeyboardInterrupt, SystemExit):
        # Leave untouched, possibly locked originals alone. Restore each file independently.
        restore_errors = restore_outputs(tracked_paths, dict(backed_up))
        cfg.clear()
        cfg.update(original_cfg)
        sync_review(root, cfg, attempt="failed")
        atomic_json(root / "project.json", cfg)
        if restore_errors:
            raise RuntimeError(f"Restore incomplete for {restore_errors}. Backup retained at {backup_dir.name}")
        raise
    finally:
        p.backend.release_between_jobs = old
        if needs_inference:
            p.backend.release_after_job()


def apply_custom_sku_selection(root, cfg, selected_skus, *, selection_revision=None):
    """Resolve each category independently: missing/auto, exact SKU, or null/none."""
    from . import pipeline as pipeline_mod
    from .storage import digest, load_active_catalog

    if not isinstance(selected_skus, dict):
        raise ValueError("selected_skus must be an object")
    base_root = pipeline_mod.ROOT
    catalog = load_active_catalog(base_root)
    by_family_id = {
        (fam, row["id"]): row
        for fam, rows in catalog.items()
        for row in rows
    }
    revision = selection_revision or cfg.get("material_revision", 1)

    def _resolve_option_rows(spec, option):
        if not isinstance(spec, dict):
            raise ValueError("Invalid material SKU selection format")
        rows = []
        # Legacy clients may send explicitly unused secondary slots.
        spec = {k:v for k,v in spec.items() if not (k in ("secondary_wood","secondary_acp") and v is None)}
        groups = ({"wood","primary_wood"},{"marble","primary_marble"},{"solid","primary_acp","acp"})
        if len(groups[2].intersection(spec))>1:
            raise ValueError("Choose one Solid Colour product")
        # Explicit primary_wood=None wins over the legacy wood alias.
        if set(spec) - set.union(*groups):
            raise ValueError("Choose one product per finish")
        def choice(*keys):
            # Presence matters: explicit null is None, not a fallback to Auto.
            return next((spec[key] for key in keys if key in spec), "auto")
        role_keys = [
            ("wood", "primary wood", choice("primary_wood", "wood")),
            ("acp", "primary acp", choice("primary_acp", "solid", "acp")),
            ("marble", "marble accent", choice("marble", "primary_marble")),
        ]

        for fam, role, pid in role_keys:
            if isinstance(pid, list):
                pid = pid[0] if pid else None
            if pid is None or pid == "none":
                continue
            if not isinstance(pid, str):
                raise ValueError(f"Invalid {fam} SKU selection")
            pid = pid.strip()
            if not pid or pid.lower() == "auto":
                pool = sorted(catalog.get(fam, []), key=lambda row: row["id"])
                if not pool:
                    if any(k in spec for k in (fam, "primary_" + fam)) or fam=="acp" and "solid" in spec:
                        from .swatch_gallery import LABELS
                        raise ValueError(f"No valid {LABELS[fam].lower()} swatch for Design {option}. Restore the catalogue or choose None.")
                    logger.warning("AUTO %s selection has no available catalog products for option %s", fam, option)
                    continue  # Empty categories have no product to apply.
                group = option if any(key in selected_skus for key in ("1","2")) else "pair"
                rng = random.Random(f"v22-selection:{cfg['seed']}:{revision}:{group}:{fam}")
                prod = rng.choice(pool)
            elif pid.lower() == "none":
                continue
            elif (fam, pid) in by_family_id:
                prod = by_family_id[(fam, pid)]
            else:
                from .swatch_gallery import LABELS
                raise ValueError(f"Unknown {LABELS[fam].lower()} SKU: {pid}")
            row = {**prod, "family": fam, "role": role}
            prepare_reference(root, cfg, option, row, catalog)
            rows.append(row)
        return rows

    # Check if per-option {'1': {...}, '2': {...}} or shared {...}
    specs = ({key: selected_skus[key] for key in ("1", "2") if key in selected_skus}
             if any(k in selected_skus for k in ("1", "2")) else {"1": selected_skus, "2": selected_skus})
    resolved = {opt: _resolve_option_rows(spec, opt) for opt, spec in specs.items()}
    cfg.setdefault("direct_material_options", {}).update(resolved)
    cfg["product_selection"] = {"mode": "per-category", "strategy": "auto-sku-or-none"}
