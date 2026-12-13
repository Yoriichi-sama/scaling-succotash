#!/usr/bin/env python3
"""Generate an offline ALEX quotation HTML from an existing brand template.

Only customer/project information, visual media and used-material BOQ data
are replaced; branding, company case studies, contact details and standard
quotation terms stay as they were in the original template.
"""
from __future__ import annotations

import argparse
import base64
from datetime import date, timedelta
import json
import mimetypes
from pathlib import Path
import re
import sys

from bs4 import BeautifulSoup

BASE = Path(__file__).resolve().parent
TEMPLATE = BASE / "ALEX_Quotation_Standalone.html"

CATEGORY_LABELS = {
    "primary_wood": "Primary wood finish",
    "secondary_wood": "Secondary wood finish",
    "wood_primary": "Primary wood finish",
    "wood_secondary": "Secondary wood finish",
    "marble": "Marble / stone finish",
    "acp": "ACP sheet",
    "glass": "Architectural glass",
    "paint": "Paint / plaster finish",
    "other": "Other visible finish",
}


def require_str(record: dict, field: str) -> str:
    value = record.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing required string field: {field}")
    return value.strip()


def project_media(base_dir: Path, relative_path: str, expected: str) -> tuple[str, Path]:
    path = Path(relative_path)
    if not path.is_absolute():
        path = base_dir / path
    path = path.resolve(strict=True)
    if not path.is_file():
        raise ValueError(f"Not a file: {path}")
    mime = mimetypes.guess_type(path.name)[0]
    if expected == "image" and mime not in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
        raise ValueError(f"Unsupported image format: {path.name}. Use JPG, PNG, WEBP or GIF.")
    if expected == "video" and mime != "video/mp4":
        raise ValueError(f"Unsupported video format: {path.name}. Use an H.264/MP4 file.")
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}", path


def set_field(soup: BeautifulSoup, field: str, value: str) -> None:
    for elem in soup.select(f'[data-field="{field}"]'):
        elem.clear()
        elem.append(value)


def set_css_background(styles: str, selector: str, uri: str) -> str:
    # Anchored within a named CSS rule to avoid touching company case-study artwork.
    rx = re.compile(r"(" + re.escape(selector) + r"\{[^}]*?url\(['\"])([^'\"]+)(['\"]\))", re.S)
    changed, n = rx.subn(lambda m: m.group(1) + uri + m.group(3), styles, count=1)
    if n != 1:
        raise RuntimeError(f"Unable to locate background image for {selector}")
    return changed


def pretty_qty(x: float | int | None) -> str:
    if x is None:
        return "0"
    return f"{x:,.2f}".rstrip("0").rstrip(".") if isinstance(x, float) else f"{x:,}"


def safe_date(value: str | None, default: date) -> str:
    if value is None:
        return default.strftime("%d %b %Y")
    try:
        return date.fromisoformat(value).strftime("%d %b %Y")
    except ValueError as exc:
        raise ValueError(f"Dates must use YYYY-MM-DD: {value}") from exc


def create_html(config_path: Path, output_path: Path, template_path: Path = TEMPLATE) -> None:
    config_path = config_path.resolve(strict=True)
    cfg = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        raise ValueError("Input must be a JSON object")
    client_name = require_str(cfg, "client_name")
    user_id = require_str(cfg, "user_id")
    job_id = require_str(cfg, "job_id")
    site = require_str(cfg, "site")
    quote_number = str(cfg.get("quote_number") or f"DRAFT-{job_id[:8]}")
    today = date.today()
    quote_date = safe_date(cfg.get("quote_date"), today)
    valid_until = safe_date(cfg.get("valid_until"), today + timedelta(days=30))

    raw_materials = cfg.get("materials_used")
    if not isinstance(raw_materials, list):
        raise ValueError("materials_used must be a list of used facade materials")

    # Omit metal and any unused or TBD items (quantity is None or <= 0).
    materials = []
    for i, item in enumerate(raw_materials):
        if not isinstance(item, dict):
            raise ValueError(f"materials_used[{i}] must be an object")
        cat = require_str(item, "category")
        if cat.lower() == "metal":
            continue
        require_str(item, "sku")
        q = item.get("quantity")
        if q is None:
            continue
        if isinstance(q, bool) or not isinstance(q, (int, float)) or not (0 <= q < 1e12):
            raise ValueError(f"Invalid quantity in materials_used[{i}]")
        if q <= 0:
            continue
        unit = item.get("unit", "sq ft")
        if not isinstance(unit, str) or not unit:
            raise ValueError(f"Invalid unit in materials_used[{i}]")
        materials.append(item)

    if not materials and cfg.get("allow_no_catalog_products") is not True:
        raise ValueError("materials_used must contain at least one used material with positive quantity")

    base_dir = config_path.parent
    final_image, _ = project_media(base_dir, require_str(cfg, "final_image"), "image")
    original_image, _ = project_media(base_dir, require_str(cfg, "original_image"), "image")
    video, _ = project_media(base_dir, require_str(cfg, "video"), "video")
    soup = BeautifulSoup(template_path.read_text(encoding="utf-8"), "html.parser")

    for field, value in {
        "client": client_name,
        "quote": quote_number,
        "date": quote_date,
        "valid": valid_until,
        "site": site,
    }.items():
        set_field(soup, field, value)
    soup.title.string = f"ALEX Panels | Façade Quotation | {client_name}"
    description = soup.select_one('meta[name="description"]')
    if description:
        description["content"] = f"ALEX Panels façade proposal for {client_name} (client ID {user_id})."
    meta = soup.new_tag("meta")
    meta["name"] = "alex-project-id"
    meta["content"] = job_id
    soup.head.append(meta)
    meta2 = soup.new_tag("meta")
    meta2["name"] = "alex-user-id"
    meta2["content"] = user_id
    soup.head.append(meta2)

    client_value = soup.select_one('.page-2 .quote-meta [data-field="client"]')
    if client_value:
        subline = soup.new_tag("div")
        subline["style"] = "margin-top:3px;font-size:8px;color:#787a75"
        subline.string = f"User ID: {user_id} · Project ID: {job_id}"
        client_value.append(subline)

    figs = soup.select('.page-3 .concept-card')
    if len(figs) != 2:
        raise RuntimeError("Expected exactly two architectural image slots")
    original_fig, final_fig = figs
    original_fig.img["src"] = original_image
    original_fig.img["alt"] = f"Original building photograph for {client_name}"
    original_fig.select_one("figcaption strong").string = "01 / Existing building"
    original_fig.select_one("figcaption span").string = "Site reference photograph"
    final_fig.img["src"] = final_image
    final_fig.img["alt"] = f"Approved façade concept for {client_name}"
    final_fig.select_one("figcaption strong").string = "02 / Final façade design"
    final_fig.select_one("figcaption span").string = "Selected material finish"

    lead = soup.select_one('.page-3 .visual-lede')
    if lead:
        lead.string = "Existing building reference and the final architectural façade design with all estimated finishes."
    video_el = soup.select_one('#video-player')
    if video_el is None or video_el.source is None:
        raise RuntimeError("Video player not found in original template")
    video_el["poster"] = final_image
    video_el.source["src"] = video
    video_el.source["type"] = "video/mp4"
    video_el["aria-label"] = f"Façade video preview for {client_name}"
    video_duration = cfg.get("video_duration_seconds")
    time_el = soup.select_one('.page-3 .video-top .time')
    if time_el:
        time_el.clear()
        if isinstance(video_duration, (int, float)) and video_duration > 0:
            time_el.append(f"{video_duration:g}-second project preview")
        else:
            time_el.append("Project video preview")
        time_el.append(soup.new_tag("br"))
        time_el.append("Press play to explore")
    video_h3 = soup.select_one('.page-3 .video-top h3')
    if video_h3:
        video_h3.clear()
        video_h3.append("Experience the final")
        video_h3.append(soup.new_tag("br"))
        video_h3.append("façade walkthrough.")

    styles = soup.style.string
    styles = set_css_background(styles, ".hero", final_image)
    styles = set_css_background(styles, ".print-video", final_image)
    soup.style.string = styles

    # Material rows: include ALL used materials (with positive quantities); never show metal or TBD items.
    tbody = soup.select_one('.page-2 .bo-table tbody')
    if tbody is None:
        raise RuntimeError("Quotation table not found in the template")
    tbody.clear()
    group_row = soup.new_tag("tr", attrs={"class": "group-row"})
    group_cell = soup.new_tag("td", colspan="4")
    group_cell.string = "A · Façade — estimated materials & finishes"
    group_row.append(group_cell)
    tbody.append(group_row)

    breakdown = soup.select_one('.page-2 .material-card .breakdown')
    if breakdown is None:
        raise RuntimeError("Material summary not found in template")
    breakdown.clear()
    total = 0.0
    units: set[str] = set()

    for idx, item in enumerate(materials, start=1):
        category = require_str(item, "category")
        sku = require_str(item, "sku")
        category_label = CATEGORY_LABELS.get(category, category.replace("_", " ").title())
        name = str(item.get("product_name") or category_label).strip()
        # Avoid repeating the SKU twice when product_name equals sku.
        if name.lower() == sku.lower() or name.lower() == category_label.lower():
            title_text = f"{category_label} · {sku}"
        else:
            title_text = f"{category_label} · {name} · {sku}"
        description = str(
            item.get("description")
            or "Approximate facade finish quantity estimated using a standard 7 ft door on the final design (±10–25% tolerance); verify on site."
        )
        unit = item.get("unit", "sq ft")
        q = float(item["quantity"])
        total += q
        units.add(unit)
        key = f"material-{idx}"
        row = soup.new_tag("tr", attrs={"class": "item-row"})
        num = soup.new_tag("td", attrs={"class": "row-num"})
        num.string = f"{idx:02d}"
        desc = soup.new_tag("td")
        title = soup.new_tag("div", attrs={"class": "item-title"})
        title.string = title_text
        p = soup.new_tag("p", attrs={"class": "item-desc"})
        p.string = description
        desc.extend([title, p])
        unit_el = soup.new_tag("td", attrs={"class": "unit"})
        unit_el.string = unit
        qty_el = soup.new_tag("td", attrs={"class": "qty", "data-qty": key})
        qty_el.string = pretty_qty(q)
        row.extend([num, desc, unit_el, qty_el])
        tbody.append(row)

        minirow = soup.new_tag("div")
        mini_name = soup.new_tag("span")
        mini_name.string = f"{category_label} · {sku}"
        mini_qty = soup.new_tag("strong")
        summary_num = soup.new_tag("span", attrs={"data-summary": key})
        summary_num.string = pretty_qty(q)
        mini_qty.append(summary_num)
        mini_qty.append(f" {unit}")
        minirow.extend([mini_name, mini_qty])
        breakdown.append(minirow)

    grand = soup.select_one('#grandQty')
    grand_unit = grand.find_next_sibling('span') if grand else None
    if grand:
        grand.string = pretty_qty(total)
    if grand_unit:
        grand_unit.string = next(iter(units)) if len(units) == 1 else ""
    total_head = soup.select_one('.page-2 .material-card .micro')
    if total_head:
        total_head.string = "Total estimated material"
    note = soup.select_one('.page-2 .material-footnote')
    if note:
        note.string = (
            "Quantities include all detected facade finishes (wood, ACP, marble/stone, glass, paint, and other visible finishes) "
            "estimated from a standard 7 ft door on the final design (±10–25% approx. tolerance). Unused materials are omitted. "
            "Verify exact quantities on site before ordering. No rates, prices or tax values are included."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text('<!DOCTYPE html>\n' + str(soup), encoding="utf-8")
    print(f"Generated: {output_path}")
    print(f"Client: {client_name} | User: {user_id} | Job: {job_id}")
    print("Included materials: " + ", ".join(x["sku"] for x in materials))


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate an ALEX quotation from a completed façade project")
    parser.add_argument("--project", required=True, type=Path, help="Path to project JSON manifest")
    parser.add_argument("--output", required=True, type=Path, help="Destination standalone .html file")
    parser.add_argument("--template", type=Path, default=TEMPLATE, help="Original ALEX standalone HTML")
    args = parser.parse_args()
    try:
        create_html(args.project, args.output, args.template)
    except (ValueError, RuntimeError, OSError, json.JSONDecodeError) as exc:
        print(f"Quotation generation failed: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
