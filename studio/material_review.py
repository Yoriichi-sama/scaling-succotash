"""Compute the review for the two currently published images, independent of worker status."""
import hashlib
import json
from .storage import atomic_json, digest


def read_record(path):
    try:
        record = json.loads(path.read_text(encoding="utf8"))
        return record if isinstance(record, dict) else {}
    except (OSError, ValueError):
        return {}


def bind_report(root, opt):
    state_file = root / "state" / f"option_{opt}.json"
    state = read_record(state_file)
    if state.get("status") != "COMPLETED":
        raise RuntimeError("Cannot publish review without completed image state")
    state["quality_sha256"] = digest(root / f"quality_option_{opt}.json")
    atomic_json(state_file, state)


def option_review(root, opt):
    state = read_record(root / "state" / f"option_{opt}.json")
    report = root / f"quality_option_{opt}.json"
    try:
        raw = report.read_bytes()
        if hashlib.sha256(raw).hexdigest() != state.get("quality_sha256"):
            raise ValueError
        qc = json.loads(raw)
        if not isinstance(qc, dict) or state.get("status") != "COMPLETED":
            raise ValueError
        notes = qc.get("warnings")
        if not isinstance(notes, list) or not all(isinstance(w, str) for w in notes):
            raise ValueError
        status = qc.get("review_status")
        if status != state.get("review_status") or status not in ("PASSED", "REVIEW_REQUIRED"):
            raise ValueError
    except (ValueError, OSError):
        qc = {}
        status, notes = "REVIEW_REQUIRED", ["Quality report missing, changed or inconsistent. Review the saved candidate."]
    if status == "REVIEW_REQUIRED" and not notes:
        notes = ["Manual review required."]
    review = {"review": status, "warnings": notes}
    if isinstance(qc.get("qc"),dict) and isinstance(qc["qc"].get("finish_checks"),dict):
        review["finish_checks"] = qc["qc"]["finish_checks"]
    return review


def sync_review(root, cfg, *, attempt=None):
    reviews = {str(i): option_review(root, i) for i in (1,2)}
    for opt in (1,2):
        valid = valid_outputs(root, cfg, opt)
        if not valid:
            reviews[str(opt)] = {"review": "REVIEW_REQUIRED",
                                 "warnings": ["Candidate missing or inconsistent with its saved inputs. Regenerate before delivery."]}
        reviews[str(opt)]["available"] = valid
    cfg["material_reviews"] = reviews
    cfg["quality_warnings"] = [f"Design {opt} — {msg}" for opt, review in reviews.items()
                               for msg in review["warnings"]]
    cfg["material_status"] = ("review_required" if any(r["review"] != "PASSED" for r in reviews.values())
                              else "completed")
    if attempt:
        cfg["last_material_attempt"] = attempt
    return reviews



def valid_outputs(root, cfg, opt):
    """Bind browser and export pixels to the recorded selection and rendered bytes."""
    from .reference_integrity import verify_selection
    try:
        state = read_record(root / "state" / f"option_{opt}.json")
        if state.get("status") != "COMPLETED":
            return False
        expected = state.get("export_sha256") or state.get("sha256")
        for name in (f"option_{opt}.png", f"final_option_{opt}.png"):
            path = root / name
            if path.is_symlink() or digest(path) != expected:
                return False
        verify_selection(root, cfg, opt)
        return True
    except (OSError, RuntimeError, TypeError, KeyError, ValueError):
        return False


def archive_identity(root, cfg):
    from .material_contract import fingerprint
    return fingerprint({
        "revision": cfg.get("material_revision"),
        "products": cfg.get("direct_material_options"),
        "reviews": cfg.get("material_reviews"),
        "states": [digest(root/"state"/f"option_{i}.json") for i in (1,2)],
    })


def current_archive(root, cfg):
    receipt = read_record(root/"state"/"images_export.json")
    try:
        return (receipt.get("identity") == archive_identity(root, cfg)
                and receipt.get("sha256") == digest(root/"images.zip"))
    except OSError:
        return False
