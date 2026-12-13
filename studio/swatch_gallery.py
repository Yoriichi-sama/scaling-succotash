"""Fast, bounded, private thumbnails for active product originals only."""
import hashlib
import io
import threading
from collections import Counter
from functools import lru_cache
from pathlib import Path
from PIL import Image, ImageOps

LABELS = {"wood":"Wood", "marble":"Marble", "acp":"Solid Colour"}
FOLDERS = {"wood":("wood",), "marble":("marble",), "acp":("solid","acp")}
_slots = threading.BoundedSemaphore(3)


def _local(root, path):
    return path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root)


def _identity(path):
    stat = path.stat()
    return str(path), stat.st_size, stat.st_mtime_ns


def gallery(root, catalog):
    root = Path(root).resolve()
    products = root / "products"
    stems = Counter(Path(r["path"]).stem.casefold() for rows in catalog.values() for r in rows)
    ids = Counter(r["id"].casefold() for rows in catalog.values() for r in rows)
    choices, index = {}, {}
    for family, folders in FOLDERS.items():
        choices[family] = []
        dirs = [products/"webp"/name for name in folders]
        dirs.extend(products/name/"webp" for name in folders)
        dirs.append(products/"webp")
        lookup = {d:{p.name.casefold():p for p in d.iterdir() if p.suffix.lower()==".webp"}
                  for d in dirs if d.is_dir() and d.resolve().is_relative_to(root)}
        for row in catalog[family]:
            original = root / row["path"]
            if not _local(root, original):
                continue
            sku, stem = row["id"], original.stem
            def find(suffix):
                for directory, files in lookup.items():
                    for name in (stem,sku, row["name"]) if isinstance(row["name"],str) else (stem,sku):
                        if directory == products/"webp" and (name not in (stem,sku) or stems[name.casefold()]>1 or ids[name.casefold()]>1):
                            continue
                        # A different product's primary preview wins over a numbered alternate.
                        candidate = (name + suffix).casefold()
                        if suffix and (candidate in ids or candidate in stems):
                            continue
                        path = files.get((name + suffix + ".webp").casefold())
                        if path and _local(root,path):
                            return path
            urls = []
            for path in (find("") or find("-1") or original,find("-2")):
                if path is None:
                    continue
                record = (_identity(path),_identity(original))
                key = hashlib.sha256(repr(record).encode()).hexdigest()[:32]
                index[key] = record
                urls.append("api/swatches/"+key+".webp")
            label = sku if sku == row["name"] else f"{sku} · {row['name']}"
            choices[family].append(dict(value=sku,label=label,previews=urls))
    return choices,index


@lru_cache(maxsize=192)
def _render(record):
    with _slots:
        for entry in dict.fromkeys(record):
            try:
                with Image.open(entry[0]) as image:
                    if image.width*image.height > 48000000 or getattr(image,"n_frames",1)>1:
                        continue
                    if image.format=="WEBP" and max(image.size)<=360 and entry[1]<=128000:
                        image.load()
                        return Path(entry[0]).read_bytes()
                    image.thumbnail((360,360), Image.Resampling.LANCZOS)
                    stream = io.BytesIO()
                    ImageOps.exif_transpose(image).convert("RGB").save(stream,format="WEBP",quality=83,method=3)
                    return stream.getvalue()
            except (ValueError,OSError,Image.DecompressionBombError):
                continue
    raise FileNotFoundError("Preview unavailable")


def preview(root, index, key):
    record = index.get(key)
    if not record:
        raise FileNotFoundError("Refresh the catalogue")
    for entry in record:
        path = Path(entry[0])
        if not _local(Path(root).resolve(),path) or entry != _identity(path):
            raise FileNotFoundError("Refresh the catalogue")
    return _render(record)
