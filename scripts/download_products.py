#!/usr/bin/env python3
"""Download and extract company products archive from Google Drive, then sync products/catalog.json."""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from studio.storage import IMAGE_EXTENSIONS, atomic_json, load_active_catalog

DEFAULT_PRODUCTS_GDRIVE_ID = "1fAt0WNIgvbPTleZFciHkRwKUvPgpPfnR"


def extract_products_zip(archive_path: Path, root: Path = ROOT) -> int:
    """Import labelled originals and WebP previews without replacing existing SKUs."""
    from studio.storage import digest
    from PIL import Image
    products = root / "products"
    products.mkdir(parents=True, exist_ok=True)
    aliases = {"wood":"wood","wooden":"wood","marble":"marble","solid":"solid",
               "solid color":"solid","solid colour":"solid","solids":"solid","acp":"solid"}
    existing = load_active_catalog(root)
    occupied = {(kind, r["id"].casefold()):root/r["path"] for kind, rows in existing.items() for r in rows}
    planned = {}
    with tempfile.TemporaryDirectory(dir=root) as tmp, zipfile.ZipFile(archive_path) as archive:
        for i,member in enumerate(archive.infolist()):
            path = Path(member.filename.replace("\\","/"))
            if (member.is_dir() or path.suffix.lower() not in IMAGE_EXTENSIONS or
                    any(p.startswith(".") or p=="__MACOSX" for p in path.parts)
                    or path.stem.lower().endswith("_catalog")):
                continue
            parts = [p.lower().replace("_"," ").replace("-"," ") for p in path.parts[:-1]]
            web = "webp" in parts or "previews" in parts
            if web and path.suffix.lower()!=".webp":
                continue
            labels = [aliases[p] for p in parts if p in aliases and p!="acp"]
            if len(set(labels))>1:
                raise ValueError(f"Ambiguous family for {path.name}")
            family = labels[-1] if labels else None
            if not family and not web:
                n = path.stem.upper()
                if re.search(r"(^|[_ -])(ALW[-_]|WOOD|TIMBER|W0)",n):
                    family="wood"
                elif re.search(r"(^|[_ -])(MA-|MARBLE|ALX-6|M0)",n):
                    family="marble"
                elif "acp" in parts or re.search(r"(^|[_ -])(ACP|SOLID)",n):
                    family="solid"
                else:
                    print(f"Skipped unclassified product {path.name}. Put it in a finish folder.",flush=True)
                    continue
            if web and not family and "acp" in parts:
                family="solid"
            if member.file_size > 128*1024*1024 or path.stem.strip().lower() in ("none","auto"):
                raise ValueError(f"Invalid swatch {path.name}")
            dest = (products/"webp" if web else products)/(family or "")/path.name
            if not dest.resolve().is_relative_to(products.resolve()):
                raise ValueError("Invalid product destination")
            candidate=Path(tmp)/str(i)
            with archive.open(member) as src, candidate.open("wb") as out:
                shutil.copyfileobj(src,out)
            with Image.open(candidate) as im:
                if web and im.format!="WEBP":
                    raise ValueError(f"Expected WebP preview {path.name}")
                im.verify()
            key = ("preview" if web else "product", "acp" if family=="solid" else family, path.stem.casefold())
            prior = planned.get(key, (None,None))[0]
            prior = prior or (None if web else occupied.get(key[1:])) or (dest if dest.exists() else None)
            if prior:
                if digest(prior)!=digest(candidate):
                    raise ValueError(f"Conflicting files for {path.name}. Assign a unique code.")
                continue
            planned[key]=(candidate,dest)
        for src,dest in planned.values():
            dest.parent.mkdir(parents=True,exist_ok=True)
            with src.open("rb") as stream,dest.open("xb") as target:
                shutil.copyfileobj(stream,target)
    atomic_json(products/"catalog.json",load_active_catalog(root))
    return len(planned)


def download_from_gdrive(file_id_or_url: str = DEFAULT_PRODUCTS_GDRIVE_ID, root: Path = ROOT) -> dict:
    """Download products.zip from Google Drive via gdown and extract into products/."""
    import gdown

    match = re.search(r"/d/([a-zA-Z0-9_-]+)|[?&]id=([a-zA-Z0-9_-]+)", file_id_or_url)
    file_id = (match.group(1) or match.group(2)) if match else file_id_or_url.strip()

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        out_zip = Path(tmp) / "products.zip"
        if file_id and "/" not in file_id:
            gdown.download(f"https://drive.google.com/uc?id={file_id}", str(out_zip), quiet=False)
        else:
            gdown.download(file_id_or_url, str(out_zip), quiet=False)
        if not out_zip.is_file() or out_zip.stat().st_size == 0:
            raise RuntimeError(
                f"Failed to download products.zip from Google Drive ({file_id_or_url}). "
                "Ensure the Drive file sharing permission is set to 'Anyone with the link'."
            )
        count = extract_products_zip(out_zip, root)

    catalog = load_active_catalog(root)
    atomic_json(root / "products/catalog.json", catalog)
    summary = {k: len(v) for k, v in catalog.items()}
    print(f"Extracted {count} product files from Google Drive. Active catalog counts: {summary}", flush=True)
    return catalog


def main():
    source = os.getenv(
        "PRODUCTS_GDRIVE_ID",
        "https://drive.google.com/file/d/1fAt0WNIgvbPTleZFciHkRwKUvPgpPfnR/view?usp=drive_link",
    )
    if len(sys.argv) > 1:
        source = sys.argv[1]
    download_from_gdrive(source, ROOT)


if __name__ == "__main__":
    main()
