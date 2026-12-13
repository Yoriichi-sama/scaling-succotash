"""Observable image-change checks, not proof of product identity or geometry."""
import json
from pathlib import Path
from PIL import Image, ImageChops, ImageStat


def document_layout_warning(source, result):
    """Heuristic: new neutral-white margins on two sides may indicate a document-like canvas.

    No OCR, no text certainty, no crop, no retry. Compare the same regions of the base.
    """
    import numpy as np
    with Image.open(source) as a, Image.open(result) as b:
        if a.size != b.size:
            return ""
        def fractions(im):
            x = np.asarray(im.convert("RGB"))
            neutral = (x.min(axis=2) >= 230) & ((x.max(axis=2) - x.min(axis=2)) < 20)
            h, w = neutral.shape
            return [float(region.mean()) for region in (neutral[:, :max(1,w//4)], neutral[:, -max(1,w//4):], neutral[:max(1,h//4), :], neutral[-max(1,h//4):, :])]
        before, after = fractions(a), fractions(b)
    suspicious = [new >= .70 and new - old >= .35 for old, new in zip(before, after)]
    if any(suspicious[:2]) and any(suspicious[2:]):
        return "Possible document-style layout or added white margins: inspect for rendered instructions and reduced building framing. Raw result retained."
    return ""


def compare_images(source, result):
    with Image.open(source) as a, Image.open(result) as b:
        if a.size != b.size:
            return {"status": "review_needed", "warning": "The material image size changed; review the framing."}
        difference = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
        mae = sum(ImageStat.Stat(difference).mean) / 3
        histogram = difference.convert("L").histogram()
        changed = 100 * sum(histogram[26:]) / sum(histogram)
        near_copy = mae < 4.0 and changed < 0.5
        layout = document_layout_warning(source, result)
        return {
            "status": "review_needed" if near_copy or layout else "change_detected",
            "mean_absolute_rgb_difference": round(mae, 4),
            "strong_pixel_change_percent": round(changed, 4),
            "warning": ("Very little changed after the material pass. Product application is unconfirmed. "
                        "Compare the saved design and product samples, or generate 2 new designs.") if near_copy else layout,
            "method": "Same-size RGB difference; strong pixels have difference luminance >25/255.",
            "thresholds": {"mean_rgb_below": 4.0, "strong_pixel_percent_below": 0.5},
            "limitation": "This detects near-copies, not materials. Small valid accents can trigger review; "
                          "lighting or geometry changes can pass without applying products.",
        }


def generation_details(project):
    """Share only useful generation fields; never export raw state, paths or tokens."""
    root = Path(project)
    cfg = json.loads((root / "project.json").read_text())
    report = {"schema_version": 1, "project_version": cfg.get("version"),
              "pipeline": cfg.get("image_pipeline"), "stages": {},
              "note": "Sampling and prompts are read from saved workflows. Image-change checks do not verify product identity."}
    stages = ["cleaned", "design_1", "design_2", "option_1", "option_2"]
    if cfg.get('version') == 22:
        report.update(stage_seeds=cfg.get("stage_seeds"), precision=cfg.get("sampling"),
                      quality_warnings=cfg.get("quality_warnings", []),
                      checkpoint_identity=cfg.get("checkpoint_identity", {}),
                      material_revision=cfg.get("material_revision", 1))
    elif cfg.get('version') == 18:
        stages += sorted(p.stem.removesuffix('_workflow') for p in (root/'state').glob('product_*_workflow.json'))
        report.update(stage_seeds=cfg.get('stage_seeds'), precision=cfg.get('sampling'),
                      quality_warnings=cfg.get('quality_warnings', []), checkpoint_identity=cfg.get('checkpoint_identity', {}),
                      note='Protected pixels are tested exactly. Semantic model review is fallible; inspect actual products and geometry.')
    for stage in stages:
        path = root / "state" / (stage + "_workflow.json")
        if not path.is_file() or path.is_symlink():
            continue
        graph = json.loads(path.read_text())
        detail = {"models": [], "prompts": [], "sampling": [], "reference_order": []}
        for entry in graph.values():
            kind, data = entry.get("class_type"), entry.get("inputs", {})
            if kind in ("UNETLoader", "StudioPrecisionLoader", "CLIPLoader", "VAELoader"):
                for key in ("unet_name", "clip_name", "vae_name"):
                    if key in data:
                        detail["models"].append(Path(data[key]).name)
            if kind in ("TextEncodeQwenImageEditPlus", "TextEncodeQwenImage21"):
                detail["prompts"].append({k: data[k] for k in ("prompt", "negative_prompt") if k in data})
            if kind == "KSampler":
                detail["sampling"].append({k: data[k] for k in
                    ("seed", "steps", "cfg", "sampler_name", "scheduler", "denoise") if k in data})
                latent = graph.get(data.get("latent_image", [None])[0], {})
                detail["sampling"][-1]["latent_source"] = latent.get("class_type")
            if kind == "QwenImage21Cache":
                detail["cache"] = {k: data[k] for k in ("device", "dtype") if k in data}
        if stage.startswith("option_") and cfg.get("material_options"):
            parts = stage.split("_")
            option = parts[1]
            family_filter = parts[2] if len(parts) == 3 else None
            if family_filter == "wood":
                src = f"design_{option}.png"
            elif family_filter == "acp":
                src = "wood_pass.png"
            elif family_filter == "marble":
                src = "acp_pass.png"
            else:
                src = cfg.get("option_sources", {}).get(option, f"design_{option}") + ".png"
            detail["reference_order"] = [src]
            if option in cfg.get("direct_material_options", {}):
                rows = cfg["direct_material_options"][option]
                if family_filter:
                    rows = [r for r in rows if r.get("family") == family_filter]
                if cfg.get("version") == 22 and not family_filter:
                    # Follow the submitted graph, including any custom family order.
                    nodes = graph.get("7", {}).get("inputs", {})
                    by_hash = {"studio_" + r["reference_sha256"] + ".png": r for r in rows
                               if r.get("reference_sha256")}
                    ordered = []
                    for idx in range(2, len(rows) + 2):
                        link = nodes.get(f"images.image_{idx}")
                        if isinstance(link, list) and link:
                            uploaded = graph.get(link[0], {}).get("inputs", {}).get("image")
                            if uploaded in by_hash:
                                ordered.append(by_hash[uploaded])
                    if len(ordered) == len(rows) == len(by_hash):
                        rows = ordered
                    if detail["sampling"]:
                        report["precision"]["material_cfg"] = detail["sampling"][0].get("cfg")
                detail["reference_order"].extend(p["name"] for p in rows)
            else:
                for kind in ("wood", "marble"):
                    detail["reference_order"].extend(p["name"] for p in cfg["material_options"][option][kind])
        state_path = root / "state" / (stage + ".json")
        if state_path.is_file() and not state_path.is_symlink():
            state = json.loads(state_path.read_text())
            if "memory_release_requested_before_submit" in state:
                detail["memory_release_requested_before_submit"] = state["memory_release_requested_before_submit"]
            if "material_change" in state:
                detail["material_change"] = state["material_change"]
        report["stages"][stage] = detail
    return report


def evaluate_design_acceptance(cleaned_path, design_path, option, sibling_path=None):
    """Evaluate a Qwen 2511 design before material application (Part 5)."""
    defects = []
    with Image.open(cleaned_path) as cleaned, Image.open(design_path) as design:
        lo, hi = design.convert("L").getextrema()
        if hi <= 4 or lo >= 251:
            defects.append("Blank black or white design")
        if cleaned.size != design.size:
            defects.append("Changed framing or canvas dimensions compared to cleaned building")
        diff_clean = ImageChops.difference(cleaned.convert("RGB"), design.convert("RGB"))
        mae_clean = sum(ImageStat.Stat(diff_clean).mean) / 3
        hist_clean = diff_clean.convert("L").histogram()
        changed_clean = 100 * sum(hist_clean[26:]) / max(1, sum(hist_clean))
        if mae_clean < 2.0 and changed_clean < 0.25:
            defects.append("Design is an exact or near copy of the cleaned unfinished building")
        elif cleaned.size == design.size:
            import numpy as np
            src = np.asarray(cleaned.convert("RGB").resize((192,192)), dtype=np.int16)
            dst = np.asarray(design.convert("RGB").resize((192,192)), dtype=np.int16)
            if min(design.size) >= 128:
                # Pixel-scale white noise has almost no adjacent correlation.
                # Ignore structured grain by requiring high variance on both axes.
                grey = np.asarray(design.convert("L"), dtype=np.float32)
                h, w = grey.shape
                grey = grey[max(0,h//2-192):h//2+192, max(0,w//2-192):w//2+192]
                variance = float(grey.var())
                if variance > 1200 and all(
                    1.86 < float(np.mean(np.diff(grey,axis=i)**2))/variance < 2.14 for i in (0,1)
                ):
                    defects.append("Unstructured image noise in the design")
            if src.std(axis=(0,1)).max() > 5:
                if np.mean(np.abs(src[:,::-1] - dst)) < 1 and mae_clean > 4:
                    defects.append("The design mirrors the cleaned building")
                # Only reject strongly correlated large translations. Ordinary
                # local lighting and material edits must not count as movement.
                import cv2
                a, b = [v.astype(np.float32).mean(axis=2) for v in (src,dst)]
                (dx,dy), confidence = cv2.phaseCorrelate(a,b)
                if confidence > .80 and max(abs(dx),abs(dy)) > 7:
                    aligned = np.roll(dst, (-round(dy),-round(dx)), axis=(0,1))
                    if np.mean(np.abs(src-aligned)) < 3:
                        defects.append("The design shifted the cleaned building")
                for field, label in ((dst-src,"uniform colour or exposure shift"),(dst+src,"colour inversion")):
                    if np.mean(np.abs(field-np.median(field,axis=(0,1)))<=2)>.995:
                        defects.append("Design is a "+label+" of the cleaned photograph")
                        break
        sibling_mae = None
        if sibling_path and Path(sibling_path).is_file():
            with Image.open(sibling_path) as sibling:
                if sibling.size == design.size:
                    diff_sib = ImageChops.difference(sibling.convert("RGB"), design.convert("RGB"))
                    sibling_mae = round(sum(ImageStat.Stat(diff_sib).mean) / 3, 4)
                    if sibling_mae < 1.5:
                        defects.append("Design 2 is nearly identical to Design 1")
    status = "FAILED" if defects else "PASSED"
    return {
        "option": option,
        "status": status,
        "defects": defects,
        "mae_vs_cleaned": round(mae_clean, 4),
        "strong_pixel_change_vs_cleaned_percent": round(changed_clean, 4),
        "mae_vs_sibling": sibling_mae,
        "limitation": "Pixel-level acceptance checks detect unchanged copies and framing mismatches; visual inspection confirms architectural completeness.",
    }


def evaluate_material_pass(prior_path, result_path, base_design_path, stage_name, *, require_change=True):
    """Evaluate a Qwen 2.1 material category pass against prior image and base 2511 design (Part 8)."""
    defects = []
    warnings = []
    with Image.open(prior_path) as prior, Image.open(result_path) as result, Image.open(base_design_path) as base:
        if prior.size != result.size or base.size != result.size:
            defects.append(f"{stage_name}: output dimensions changed compared to input/base design")
            return {
                "stage": stage_name,
                "review_status": "FAILED",
                "defects": defects,
                "warnings": warnings,
            }
        from .candidate_checks import native_warnings
        alignment = {}
        warnings.extend(native_warnings(base, result, stage_name, alignment=alignment))
        diff_prior = ImageChops.difference(prior.convert("RGB"), result.convert("RGB"))
        mae_prior = sum(ImageStat.Stat(diff_prior).mean) / 3
        hist_prior = diff_prior.convert("L").histogram()
        changed_prior = 100 * sum(hist_prior[26:]) / max(1, sum(hist_prior))

        diff_base = ImageChops.difference(base.convert("RGB"), result.convert("RGB"))
        mae_base = sum(ImageStat.Stat(diff_base).mean) / 3
        hist_base = diff_base.convert("L").histogram()
        changed_base = 100 * sum(hist_base[26:]) / max(1, sum(hist_base))

    if mae_prior < 1.5 and changed_prior < 0.2:
        if require_change:
            defects.append(f"{stage_name}: output is an exact or near copy of the prior image")
        else:
            warnings.append(f"{stage_name}: output is unchanged; destination or material transfer is unverified")
    elif mae_prior < 3.5 and changed_prior < 0.5:
        warnings.append(f"{stage_name}: very subtle change detected; verify product finish visually")

    if changed_base > 70.0 and mae_base > 45.0:
        warnings.append(f"{stage_name}: large visual drift from approved 2511 design ({changed_base:.1f}% pixels changed); inspect protected windows, doors, lighting, and paint")

    layout = document_layout_warning(base_design_path, result_path)
    if layout:
        warnings.append(layout)
    review_status = "FAILED" if defects else ("REVIEW_REQUIRED" if warnings else "PASSED")
    return {
        "stage": stage_name,
        "review_status": review_status,
        "defects": defects,
        "warnings": warnings,
        "alignment": alignment,
        "mae_vs_prior": round(mae_prior, 4),
        "strong_pixel_change_vs_prior_percent": round(changed_prior, 4),
        "mae_vs_base_design": round(mae_base, 4),
        "strong_pixel_change_vs_base_percent": round(changed_base, 4),
        "note": "Unchanged-output and drift checks do not prove exact SKU texture fidelity; visually verify product appearance and protected details.",
    }
