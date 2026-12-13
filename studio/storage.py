import contextlib
import time
import uuid
import sys
if sys.platform == 'win32':
    import msvcrt
else:
    import fcntl
import hashlib
import json
import os
import zipfile
from pathlib import Path
from .settings import REFERENCE_PIPELINE, V18_PIPELINE

ROOT = Path(__file__).resolve().parents[1]


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
        # A concurrent status reader can briefly block atomic replacement on Windows.
        for attempt in range(6):
            try:
                temporary.replace(path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.01 * 2**attempt)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


def digest(path):
    hasher = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def product_list(config, kind, option=None):
    source = config.get("material_options", {}).get(str(option), config) if option is not None else config
    value = source[kind]
    return [value] if isinstance(value, dict) else value


def reference_names(config, kind, option=None):
    products = product_list(config, kind)
    v18 = config.get('image_pipeline') == V18_PIPELINE or config.get('version') == 18
    if (not products and not v18) or len(products) > (128 if v18 else 11 if kind == "wood" else 4):
        raise ValueError(f"Invalid {kind} product count")
    names = ([f"{kind}_reference.png"] if len(products) == 1 else
             [f"{kind}_reference_{i:02d}.png" for i in range(1, len(products) + 1)])
    if option is not None:
        by_id = {p["id"]: name for p, name in zip(products, names)}
        return [by_id[p["id"]] for p in product_list(config, kind, option)]
    return names


def saved_design_files(project):
    """Only completed, unmodified design exports may be shared or packaged."""
    project = Path(project)
    names = []
    for option in (1, 2):
        name = f"design_{option}.png"
        path = project / name
        try:
            state = json.loads((project / 'state' / f'design_{option}.json').read_text())
            expected = state.get('export_sha256') or state.get('sha256')
            if state.get('status') == 'COMPLETED' and path.is_file() and not path.is_symlink() and digest(path) == expected:
                names.append(name)
        except (OSError, ValueError, AttributeError):
            continue
    return names


@contextlib.contextmanager
def gpu_lock(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "pipeline.lock").open("a") as lock:
        try:
            if sys.platform == 'win32':
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                except PermissionError as exc:
                    raise BlockingIOError from exc
            else:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another studio session is running. Finish it before starting this one.")
        try:
            yield
        finally:
            if sys.platform == 'win32':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def package_project(project, selected):
    project = Path(project)
    if not (project / "project.json").is_file():
        raise RuntimeError("Cannot package unfinished project: missing project.json")
    from .settings import V18_PIPELINE
    if json.loads((project / "project.json").read_text()).get("image_pipeline") == V18_PIPELINE:
        from .delivery import package_v18
        return package_v18(project, video=True)
    archive = project / "deliverables.zip"
    # Explicit allowlist: no logs, machine paths, credentials or preview tokens.
    names = ["original.png", "cleaned.png", "option_1.png", "option_2.png",
             "selected.png", "showcase.mp4", "project_summary.txt"]
    if not (project / "project.json").is_file():
        raise RuntimeError("Cannot package unfinished project: missing project.json")
    config = json.loads((project / "project.json").read_text())
    names += saved_design_files(project)
    if config.get("image_pipeline") == REFERENCE_PIPELINE:
        names += ["reference_1.png", "reference_2.png"]
    names += reference_names(config, "wood") + reference_names(config, "marble")
    from .estimates import report_files
    names += report_files(project)
    missing = [name for name in names if not (project / name).is_file()]
    if missing:
        raise RuntimeError("Cannot package unfinished project: " + ", ".join(missing))
    temporary = project / "deliverables.zip.part"
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as z:
        for name in names:
            z.write(project / name, project.name + "/" + name)
        from .quality import generation_details
        z.writestr(project.name + "/generation_details.json", json.dumps(generation_details(project), indent=2))
    with zipfile.ZipFile(temporary) as z:
        if z.testzip():
            raise RuntimeError("Output ZIP verification failed")
    temporary.replace(archive)
    return archive


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}


from functools import lru_cache

@lru_cache(maxsize=2048)
def _readable_product(path, size, modified):
    from PIL import Image
    try:
        with Image.open(path) as image:
            if image.width*image.height > 48_000_000 or getattr(image,"n_frames",1)>1:
                return False
            image.verify()
        return True
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return False

def load_active_catalog(root=ROOT):
    """Load products/catalog.json, keeping existing files and auto-registering any new images in products/{wood,acp,marble}."""
    root = Path(root)
    cat_path = root / "products/catalog.json"
    raw = json.loads(cat_path.read_text(encoding="utf-8")) if cat_path.is_file() else {}
    from .swatch_gallery import FOLDERS
    catalog = {}
    root = root.resolve()
    for kind, names in FOLDERS.items():
        rows, seen, ids = [], set(), set()
        def register(row):
            rel = row.get("path")
            if not isinstance(rel, str):
                return
            path = root / rel
            if ("webp" in [p.lower() for p in Path(rel).parts[:-1]] or
                    path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file() or
                    path.is_symlink() or not path.resolve().is_relative_to(root)):
                return
            resolved = path.resolve()
            stat = path.stat()
            if not _readable_product(resolved, stat.st_size, stat.st_mtime_ns):
                return
            if resolved in seen:
                return
            pid = row.get("id")
            if not isinstance(pid,str) or not pid.strip():
                return
            if pid.strip().lower() in ("auto","none"):
                raise ValueError(f"Reserved product code {pid}. Rename this swatch.")
            if pid in ids:
                raise ValueError(f"Duplicate product ID {pid} in {names[0]}. Give each file a unique code.")
            seen.add(resolved)
            ids.add(pid)
            rows.append({**row,"name":row.get("name") or pid})
        for name in names:
            for row in raw.get(name,[]):
                register(row)
        for folder in [root/"products"/sub/name for sub in ("","textures") for name in names]:
            if folder.is_dir() and not folder.is_symlink():
                for img in sorted(folder.iterdir()):
                    if img.name.startswith(".") or img.suffix.lower() not in IMAGE_EXTENSIONS:
                        continue
                    register({"id":img.stem,"name":img.stem,"path":img.relative_to(root).as_posix()})
        catalog[kind] = rows
    return catalog
