"""Bind normalized references to catalogue bytes, independently of the cache."""
from pathlib import Path
import io
import hashlib
import tempfile
from .images import normalize, reference_cache_key
from .storage import digest, load_active_catalog


def source_bytes(source, row, cfg):
    """Read once. Pin the original across selections, even for a hashless catalogue."""
    data = source.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    pin = cfg.get("material_sources", {}).get(row["family"], {}).get(row["id"])
    for expected in (pin, row.get("sha256"), row.get("source_sha256")):
        if expected and expected != sha:
            raise ValueError(f"Material source changed for {row['id']}. Restore the approved catalogue or start a new project.")
    return data, sha


def prepare_reference(root, cfg, opt, row, catalog):
    from .pipeline import ROOT
    fam, sku = row["family"], row["id"]
    matches = [r for r in catalog.get(fam, []) if r["id"] == sku]
    if len(matches) != 1 or matches[0]["path"] != row.get("path"):
        raise ValueError(f"Missing or ambiguous catalogue source for {fam} {sku}")
    source = (ROOT / row["path"]).resolve()
    if not source.is_relative_to(ROOT.resolve()) or not source.is_file():
        raise ValueError(f"Invalid catalogue source for {sku}")
    data, sha = source_bytes(source, row, cfg)
    if matches[0].get("sha256") and matches[0]["sha256"] != sha:
        raise ValueError(f"Catalogue source checksum mismatch for {sku}")
    key = reference_cache_key(sha)
    name = f"custom_{opt}_{fam}_{key[:20]}.png"
    ref = root / name
    # R11 recorded a digest of whatever was on disk. Only reuse a digest derived
    # from a known normalization in this version, bound to source and settings.
    expected = row.get("reference_sha256") if row.get("normalization_key") == key else None
    if not (expected and not ref.is_symlink() and ref.is_file() and digest(ref) == expected):
        with tempfile.TemporaryDirectory(dir=root) as directory:
            temp = Path(directory) / "swatch.png"
            normalize(io.BytesIO(data), temp, material=True)
            expected = digest(temp)
            temp.replace(ref)
    cfg.setdefault("material_sources", {}).setdefault(fam, {})[sku] = sha
    row.update(reference=name, source_sha256=sha, normalization_key=key, reference_sha256=expected)


def refresh(root, cfg, options):
    from .pipeline import ROOT
    catalog = load_active_catalog(ROOT)
    for opt in options:
        for row in cfg["direct_material_options"].get(str(opt), []):
            prepare_reference(root, cfg, opt, row, catalog)


def require_bound_inputs(rows, request):
    if len(rows) != len(request["references"]):
        raise ValueError("Unexpected material reference count")
    for row, actual in zip(rows, request["references"]):
        if (not actual["sha256"] or not actual["source_sha256"] or
                actual["sha256"] != row.get("reference_sha256") or
                actual["source_sha256"] != row.get("source_sha256") or
                row.get("normalization_key") != reference_cache_key(actual["source_sha256"])):
            raise ValueError(f"Material source or reference changed for {row['id']}")



def saved_request(root, opt):
    """R11 native stores the full request inside its attempt; projection stores it inline."""
    from .material_contract import fingerprint
    from .material_review import read_record
    state = read_record(root / "state" / f"option_{opt}.json")
    saved = read_record(root / f"material_inputs_{opt}.json")
    request = saved.get("request")
    if request is None:
        attempt = (root / saved.get("attempt_directory", "")).resolve()
        if attempt.is_relative_to((root / "material_attempts").resolve()):
            request = read_record(attempt / "inputs.json").get("request")
    if (not isinstance(request, dict) or fingerprint(request) != state.get("material_request_fingerprint")
            or fingerprint(request) != saved.get("material_request_fingerprint")):
        raise RuntimeError(f"Design {opt} has inconsistent material reference records. Resume before exporting.")
    return request


def recover_sources(root, cfg):
    """Never take a changed live file as proof of what an existing design used."""
    for opt in (1, 2):
        rows = cfg.get("direct_material_options", {}).get(str(opt), [])
        if not rows or not (root / f"material_inputs_{opt}.json").is_file():
            continue
        if all(cfg.get("material_sources", {}).get(r["family"], {}).get(r["id"]) for r in rows):
            continue
        for entry in saved_request(root, opt)["references"]:
            family, sku, sha = entry["family"], entry["id"], entry.get("source_sha256")
            if not sha:
                raise ValueError(f"Missing historical source identity for {sku}")
            pins = cfg.setdefault("material_sources", {}).setdefault(family, {})
            if pins.setdefault(sku,sha) != sha:
                raise ValueError(f"Conflicting historical source hashes for {sku}")


def verify_selection(root, cfg, opt):
    request = saved_request(root, opt)
    rows = cfg.get("direct_material_options", {}).get(str(opt), [])
    if (len(rows) != len(request["references"]) or
            request.get("surface_map") != cfg.get("surface_maps", {}).get(str(opt)) or
            request["base"] != digest(root / f"design_{opt}.png")):
        raise RuntimeError("Saved reference selection or design has changed")
    for row, actual in zip(rows, request["references"]):
        if (any(row.get(k) != actual.get(k) for k in ("family","id","role"))
                or row.get("reference_sha256") != actual.get("sha256")
                or (row.get("source_sha256") and row["source_sha256"] != actual.get("source_sha256"))):
            raise RuntimeError("Selected material reference does not match the rendered design")
