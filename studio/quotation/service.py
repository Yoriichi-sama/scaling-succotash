"""Integration service to build quotation_project.json and ALEX_Quotation.html after WAN video generation."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .generate_quotation import create_html

ROLE_TO_CATEGORY = {
    "primary wood": "primary_wood",
    "secondary wood": "secondary_wood",
    "primary acp": "acp",
    "secondary acp": "acp",
    "marble accent": "marble",
}

ALL_ESTIMATED_FAMILIES = ("wood", "acp", "marble", "paint", "glass", "other")

DEFAULT_MATERIAL_META = {
    "wood": ("primary_wood", "EST-WOOD", "Wood finish / wooden panels"),
    "acp": ("acp", "EST-ACP", "ACP / composite panels"),
    "marble": ("marble", "EST-MARBLE", "Marble / stone finish"),
    "paint": ("paint", "EST-PAINT", "Exterior paint / plaster finish"),
    "glass": ("glass", "EST-GLASS", "Architectural glass / glazing"),
    "other": ("other", "EST-OTHER", "Other visible facade finish"),
}


def _estimated_quantities_by_family(root: Path, selected: int, backend=None) -> dict[str, float]:
    """Return estimated sq ft for EVERY used material category (> 0 sq ft, excluding metal)."""
    report_file = root / f"materials_{selected}.json"
    if not report_file.is_file() and backend is not None and os.getenv("MATERIAL_REPORTS", "1") != "0":
        try:
            from ..estimates import ensure_reports
            ensure_reports(root, backend)
        except Exception:
            pass
    if not report_file.is_file():
        return {}
    try:
        report = json.loads(report_file.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not report.get("area_available"):
        return {}
    totals: dict[str, float] = {}
    for row in report.get("rows", []):
        key = row.get("key")
        if key not in ALL_ESTIMATED_FAMILIES:
            continue
        if (row.get("coverage_percent") or 0) <= 0:
            continue
        val = row.get("with_waste_ft2")
        if val is None:
            val = row.get("area_ft2")
        if val is None:
            rng = row.get("with_waste_ft2_range") or row.get("area_ft2_range")
            if isinstance(rng, list) and len(rng) == 2 and all(isinstance(x, (int, float)) for x in rng):
                val = round((rng[0] + rng[1]) / 2.0, 2)
        if isinstance(val, (int, float)) and val > 0:
            totals[key] = round(float(val), 2)
    return totals


def _materials_from_project(root: Path, cfg: dict, selected: int, backend=None) -> list[dict]:
    """Build quotation BOQ rows for ALL used materials (no metal, no unused/TBD items)."""
    inputs_file = root / f"material_inputs_{selected}.json"
    if inputs_file.is_file():
        data = json.loads(inputs_file.read_text(encoding="utf-8"))
        rows = data.get("products", [])
    else:
        rows = cfg.get("direct_material_options", {}).get(str(selected), [])

    family_totals = _estimated_quantities_by_family(root, selected, backend=backend)
    family_counts: dict[str, int] = {}
    for row in rows:
        fam = row.get("family") or "wood"
        family_counts[fam] = family_counts.get(fam, 0) + 1

    family_seen: dict[str, int] = {}
    covered_families: set[str] = set()
    materials: list[dict] = []

    # 1. Map selected catalog SKUs (wood, ACP, marble) ONLY when actually used (qty > 0).
    for row in rows:
        fam = row.get("family") or "wood"
        role = (row.get("role") or fam or "").lower()
        category = ROLE_TO_CATEGORY.get(role) or (
            "marble" if fam == "marble" else ("acp" if fam == "acp" else "primary_wood")
        )
        idx = family_seen.get(fam, 0)
        family_seen[fam] = idx + 1
        total_ft2 = family_totals.get(fam)
        qty = row.get("quantity")
        if qty is None and total_ft2 is not None:
            count = family_counts.get(fam, 1)
            if count == 1:
                qty = round(total_ft2, 2)
            elif count == 2:
                share = 0.6 if "primary" in role or idx == 0 else 0.4
                qty = round(total_ft2 * share, 2)
            else:
                qty = round(total_ft2 / count, 2)

        # Skip unused / unmeasured materials so "TBD" rows never appear in the quotation.
        if qty is None or not isinstance(qty, (int, float)) or qty <= 0:
            continue

        covered_families.add(fam)
        materials.append({
            "category": category,
            "sku": str(row.get("id", "")),
            "product_name": str(row.get("name", row.get("id", ""))),
            "unit": str(row.get("unit") or "sq ft"),
            "quantity": round(float(qty), 2),
        })

    # 2. Add ALL other detected materials (glass, paint, other, plus any detected
    #    wood/ACP/marble without a catalog SKU) that have positive area.
    for fam in ALL_ESTIMATED_FAMILIES:
        if fam in covered_families:
            continue
        est_qty = family_totals.get(fam)
        if est_qty is None or est_qty <= 0:
            continue
        category, default_sku, default_name = DEFAULT_MATERIAL_META[fam]
        materials.append({
            "category": category,
            "sku": default_sku,
            "product_name": default_name,
            "description": "Approximate visible facade area estimated using a standard 7 ft door on the final design (±10–25% tolerance).",
            "unit": "sq ft",
            "quantity": round(float(est_qty), 2),
        })

    return materials


def generate_project_quotation(project_dir: str | Path, data: dict, backend=None) -> Path:
    root = Path(project_dir).resolve()
    cfg = json.loads((root / "project.json").read_text(encoding="utf-8"))
    if cfg.get("stale_downstream", {}).get("video"):
        raise ValueError("Regenerate the video for the current materials before creating a quotation")
    selected = cfg.get("selected")
    if selected not in (1, 2):
        raise ValueError("Select a final design and generate the WAN video before creating a quotation")

    original = root / "original.png"
    final_img = root / "selected_final.png"
    if not final_img.is_file():
        final_img = root / f"option_{selected}.png"
    video = root / "showcase_combined.mp4"
    if not video.is_file():
        video = root / "showcase.mp4"
    if not original.is_file() or not final_img.is_file() or not video.is_file():
        raise ValueError("Original image, selected final design, and generated WAN video must exist before generating the quotation")

    raw_override = data.get("json_payload")
    if isinstance(raw_override, str) and raw_override.strip():
        payload = json.loads(raw_override)
        if not isinstance(payload, dict):
            raise ValueError("Quotation JSON must be an object")
    else:
        payload = dict(data)

    raw_materials = payload.get("materials_used") or _materials_from_project(root, cfg, selected, backend=backend)
    # Strictly drop any unused / TBD items (quantity is None or <= 0) and metal items.
    materials = [
        item for item in raw_materials
        if isinstance(item, dict)
        and str(item.get("category", "")).lower() != "metal"
        and isinstance(item.get("quantity"), (int, float))
        and not isinstance(item.get("quantity"), bool)
        and item["quantity"] > 0
    ]
    if not materials:
        raise ValueError("No estimated facade materials with positive area were found. Run or refresh the material report first.")

    video_meta = cfg.get("video") or {}
    duration = payload.get("video_duration_seconds")
    if duration is None:
        duration = video_meta.get("combined_seconds") or video_meta.get("seconds")

    manifest_data = {
        "job_id": str(payload.get("job_id") or root.name),
        "client_name": str(payload.get("client_name") or "").strip(),
        "user_id": str(payload.get("user_id") or "").strip(),
        "site": str(payload.get("site") or "").strip(),
        "quote_number": (str(payload["quote_number"]).strip() if payload.get("quote_number") else None),
        "quote_date": payload.get("quote_date") or None,
        "valid_until": payload.get("valid_until") or None,
        "original_image": str(original),
        "final_image": str(final_img),
        "video": str(video),
        "video_duration_seconds": duration,
        "materials_used": materials,
        "allow_no_catalog_products": False,
    }

    manifest = root / "quotation_project.json"
    manifest.write_text(json.dumps(manifest_data, indent=2, ensure_ascii=False), encoding="utf-8")
    output = root / "ALEX_Quotation.html"
    create_html(manifest, output)
    return output
