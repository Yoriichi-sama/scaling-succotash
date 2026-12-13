#!/usr/bin/env python3
"""Sync products/catalog.json with actual image files in products/{wood,acp,marble}."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.storage import load_active_catalog, atomic_json


def main():
    catalog = load_active_catalog(ROOT)
    atomic_json(ROOT / "products/catalog.json", catalog)
    for kind in ("wood", "acp", "marble"):
        rows = catalog.get(kind, [])
        print(f"{kind}: {len(rows)} products -> " + ", ".join(f"{r['id']} ({r['name']})" for r in rows))


if __name__ == "__main__":
    main()
