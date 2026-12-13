"""Private browser workspace around the existing resumable GPU pipeline."""
import base64
import binascii
import datetime
import io
import json
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from PIL import Image
from .preview import CATALOG_IMAGES, catalogue
from . import prompts, material_batch
from .comfy import ComfyClient
from .pipeline import Pipeline, create_project, create_design_variation
from .settings import validate_seed, DIRECT_PIPELINE, V18_PIPELINE
from . import showcase
from .storage import ROOT, atomic_json, gpu_lock, product_list, reference_names, package_project, saved_design_files, digest
from .workflows import required_classes

MAX_IMAGE = 12 * 1024 * 1024
MAX_BODY = 17 * 1024 * 1024
STAGES = [("cleaned", "Clean the building"), ("design_1", "Create design 1"),
          ("design_2", "Create design 2"), ("option_1", "Apply accents to design 1"),
          ("option_2", "Apply accents to design 2")]
FILES = {"original.png", "cleaned.png", "design_1.png", "design_2.png", "option_1.png", "option_2.png", "images.zip",
         "cleaned_building.png", "design_option_1.png", "design_option_2.png", "final_option_1.png", "final_option_2.png", "raw_material_option_1.png", "raw_material_option_2.png"}
ASSETS = {"index.html": "text/html; charset=utf-8", "app.css": "text/css; charset=utf-8",
          "app.js": "text/javascript; charset=utf-8", "catalog.css": "text/css; charset=utf-8"}


def project_stages(config):
    return STAGES


class BusyError(RuntimeError):
    pass


def read_json(path, fallback=None):
    try:
        return json.loads(Path(path).read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {} if fallback is None else fallback


def questionnaire(manager=None):
    def choices(mapping):
        return [{"value": key, "label": value[0]} for key, value in mapping.items()]
    from .prompts_v18 import BUILDING_TYPES
    result = {"building_types": [{"value": k, "label": v} for k, v in BUILDING_TYPES.items()], "subtypes": {kind: choices(values) for kind, values in prompts.BUILDING_SUBTYPES.items()},
            "themes": {kind: choices(values) for kind, values in prompts.THEMES.items()},
            "palettes": choices(prompts.PALETTES), "finishes": choices(prompts.FINISHES),
            "max_image_bytes": MAX_IMAGE}
    from .storage import load_active_catalog
    from . import pipeline as pipeline_mod
    cat = load_active_catalog(pipeline_mod.ROOT)
    from .swatch_gallery import gallery, LABELS
    result["catalog"], index = gallery(pipeline_mod.ROOT,cat)
    result["finish_labels"] = LABELS
    if manager is not None:
        manager.swatches = index
    result["allow_sign_text"] = False
    result["palettes"][0]["label"] = "Auto · match the theme"
    result["finishes"][0]["label"] = "Auto · let the model choose"
    return result


def validate_preferences(data):
    allowed = {"building_type", "subtype", "theme", "palette", "finish", "business_name", "seed"}
    if not isinstance(data, dict) or set(data) - allowed:
        raise ValueError("Choose only the listed design settings")
    result = {"building_type": "residential", "subtype": "house", "theme": "warm-modern",
              "palette": "auto", "finish": "auto", "seed": -1, **data}
    for key in ("building_type", "subtype", "theme", "palette", "finish"):
        if not isinstance(result[key], str):
            raise ValueError(f"Invalid {key.replace('_', ' ')}")
    validate_seed(result["seed"])
    prompts.normalize_name(result.get("business_name", ""))  # Validate legacy clients, then discard sign text.
    result["business_name"] = ""
    prompts.balanced_elevation_prompt(result["building_type"], result["theme"], result["subtype"],
                                      result["business_name"], result["palette"], result["finish"])
    return result


def decode_upload(encoded):
    if not isinstance(encoded, str) or len(encoded) > MAX_IMAGE * 4 // 3 + 4:
        raise ValueError("Choose a JPG, PNG or WebP image up to 12 MB")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > MAX_IMAGE:
            raise ValueError("Image must be between 1 byte and 12 MB")
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ("JPEG", "PNG", "WEBP"):
                raise ValueError("Use a JPG, PNG or WebP image")
            if min(image.size) < 64 or image.width * image.height > 40_000_000:
                raise ValueError("Image must be at least 64 pixels per side and at most 40 megapixels")
            image.verify()
        return raw
    except (binascii.Error, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("The image could not be read. Choose a valid JPG, PNG or WebP") from exc


def package_images(project):
    if read_json(project / "project.json").get("image_pipeline") == V18_PIPELINE:
        from .delivery import package_v18
        return package_v18(project, video=False)
    cfg = read_json(project / "project.json")
    names = ["original.png", "cleaned.png", "option_1.png", "option_2.png"]
    names += saved_design_files(project)
    names += reference_names(cfg, "wood") + reference_names(cfg, "marble")
    if any(not (project / name).is_file() for name in names):
        raise RuntimeError("Both final designs must finish before creating the image ZIP")
    summary = ["Front elevation designs", f"Building: {cfg['building_type']} / {cfg.get('subtype', '')}",
               f"Theme: {cfg['theme']}", f"Surface brief: {cfg.get('facade_balance', '')}",
               "Inspect geometry and material appearance against the cleaned photo."]
    for option in (1, 2):
        for kind in ("wood", "marble"):
            summary.append(f"Option {option} {kind} candidates: " + ", ".join(p["name"] for p in product_list(cfg, kind, option)))
    archive = project / "images.zip"
    temporary = archive.with_suffix(".zip.part")
    with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as output:
        for name in names:
            output.write(project / name, project.name + "/" + name)
        output.writestr(project.name + "/design_summary.txt", "\n".join(summary) + "\n")
        from .quality import generation_details
        output.writestr(project.name + "/generation_details.json", json.dumps(generation_details(project), indent=2))
    temporary.replace(archive)
    return archive


class StudioManager:
    def __init__(self, data_dir, backend_factory=None, prepare_catalog=None):
        self.prepare_catalog = prepare_catalog
        self.data = Path(data_dir).resolve()
        self.projects = self.data / "projects"
        self.projects.mkdir(parents=True, exist_ok=True)
        self.backend_factory = backend_factory or (lambda: ComfyClient(
            os.getenv("COMFYUI_URL", "http://127.0.0.1:8188"), int(os.getenv("STAGE_TIMEOUT", "7200")), self.data))
        self.lock = threading.Lock()
        self.active = None
        self.worker = None
        self.health_cache = (0, False)
        self.public_host = None

    def project(self, identity):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", identity):
            raise ValueError("Invalid project")
        root = self.projects / identity
        if root.is_symlink() or root.resolve().parent != self.projects or not (root / "project.json").is_file():
            raise FileNotFoundError("Project not found")
        return root

    def health(self):
        stamp, online = self.health_cache
        if time.monotonic() - stamp > 10:
            try:
                backend = self.backend_factory()
                # Keep an unavailable GPU engine from stalling the web interface.
                response = backend.session.get(backend.url + "/system_stats", timeout=(1, 2))
                online = response.ok
            except Exception:
                online = False
            self.health_cache = (time.monotonic(), online)
        return {"online": online, "active_project": self.active}

    def snapshot(self, identity):
        root = self.project(identity)
        cfg, job = read_json(root / "project.json"), read_json(root / "web_job.json")
        active = self.active == identity
        status = job.get("status", "ready")
        if status == "running" and not active:
            status = "interrupted"
        changing_images = active and job.get("operation") != "video"
        states, image_states = [], {}
        for key, label in project_stages(cfg):
            saved = read_json(root / "state" / (key + ".json"))
            image_states[key] = saved
            state = saved.get("status", "PENDING")
            if state == "complete":
                state = "COMPLETED"
            states.append({"key": key, "label": label, "status": state.lower()})
        files = sorted(name for name in FILES if (root / name).is_file() and not (root / name).is_symlink())
        designs = saved_design_files(root)
        files = [name for name in files if name not in ('design_1.png', 'design_2.png') or name in designs]
        # A ComfyUI job can finish before its image export has been fully written.
        checksum = "export_sha256" if cfg.get("geometry") else "sha256"
        files = [name for name in files if name not in {"cleaned.png", "option_1.png", "option_2.png"} or
                 (image_states.get(Path(name).stem, {}).get("status") == "COMPLETED" and
                  image_states[Path(name).stem].get(checksum))]
        alias_sources = {"cleaned_building.png":"cleaned.png", "design_option_1.png":"design_1.png", "design_option_2.png":"design_2.png", "final_option_1.png":"option_1.png", "final_option_2.png":"option_2.png", "selected_final.png":"selected.png"}
        files = [name for name in files if name not in alias_sources or alias_sources[name] in files]
        ready = all(f"option_{i}.png" in files for i in (1, 2))
        if cfg.get("generation_mode") == "v22-complete-elevation":
            from .material_review import current_archive, sync_review
            if not active and (ready or cfg.get("material_reviews") or cfg.get("material_status") in ("completed","review_required")):
                reviews = sync_review(root, cfg)
                for opt, review in reviews.items():
                    if not review["available"]:
                        ready = False
                        files = [f for f in files if f not in (f"option_{opt}.png", f"final_option_{opt}.png", f"raw_material_option_{opt}.png")]
            if "images.zip" in files and (changing_images or not ready or not current_archive(root, cfg)):
                files.remove("images.zip")
        if cfg.get("guided") and not active and not ready and status != "failed":
            status = "interrupted"
            cfg["material_status"] = "pending"
            job["stage"] = "Ready to apply finishes automatically"
            job["error"] = "Resume to apply your saved finishes automatically. Generate a fresh pair for new base designs."
        label = prompts.BUILDING_SUBTYPES.get(cfg.get("building_type"), {}).get(cfg.get("subtype"), ["Building"])[0]
        theme = prompts.THEMES.get(cfg.get("building_type"), {}).get(cfg.get("theme"), [cfg.get("theme", "")])[0]
        design_round = cfg.get("design_round", 1)
        round_label = f" · Round {design_round}" if design_round > 1 else ""
        hashes, wood_boxes, alignment_options, finish_checks = {}, {}, [], {}
        for i in (1, 2):
            if f"option_{i}.png" not in files:
                continue
            hashes[str(i)] = image_states[f"option_{i}"][checksum]
            report_path = root/f"quality_option_{i}.json"
            if (not report_path.is_file() or report_path.is_symlink() or
                    image_states[f"option_{i}"].get("quality_sha256") != digest(report_path)):
                continue
            report = read_json(report_path)
            qc = report.get("qc") if isinstance(report, dict) else None
            if isinstance(qc, dict) and isinstance(qc.get("finish_checks"), dict):
                finish_checks[str(i)] = qc["finish_checks"]
            alignment = qc.get("alignment") if isinstance(qc, dict) else None
            if isinstance(alignment, dict) and alignment.get("exportable") is True:
                alignment_options.append(str(i))
            boxes = qc.get("wood_review_boxes") if isinstance(qc, dict) else None
            if isinstance(boxes, list) and qc.get("wood_review_sha256") == hashes[str(i)]:
                wood_boxes[str(i)] = boxes[:24]
        return {"id": identity, "title": f"{label} · {theme}{round_label}", "status": status, "active": active,
                "has_base_design_stage": cfg.get("image_pipeline") != DIRECT_PIPELINE,
                "quality_warnings": cfg.get("quality_warnings", []),
                "guided": False,
                "blocked_designs": list(cfg.get("blocked_designs",{})),
                "design_round": design_round, "parent_project": cfg.get("parent_project"),
                "can_redesign": bool(cfg.get("geometry") and "cleaned.png" in files),
                "unchanged_material_options": [i for i in (1, 2) if image_states.get(f"option_{i}", {}).get("matches_base_design")],
                "material_reviews": cfg.get("material_reviews", {}),
                "last_material_attempt": cfg.get("last_material_attempt"),
                "material_warnings": {str(i): " ".join(cfg.get("material_reviews", {}).get(str(i), {}).get("warnings", [])) or image_states.get(f"option_{i}", {}).get("material_change", {}).get("warning", "")
                                      for i in (1, 2)},
                "videos": showcase.available(root, hashes) if ready and not changing_images else {},
                "video_option": job.get("option") if job.get("operation") == "video" else None,
                "operation": job.get("operation", "images"),
                "stage": job.get("stage", ""), "error": job.get("error", ""), "stages": states,
                "files": files, "images_ready": ready, "selected": cfg.get("selected"),
                "material_status": cfg.get("material_status", "completed" if ready else "pending"),
                "material_revision": cfg.get("material_revision", 1),
                "material_comparison_options": material_batch.eligible_options(root, cfg),
                "material_comparison": material_batch.latest(root),
                "mapped_options": list(cfg.get("surface_maps",{})),
                "finish_checks": finish_checks, "alignment_options": alignment_options, "option_hashes": hashes, "wood_review_boxes": wood_boxes,
                "design_hashes": {str(i): digest(root/f"design_{i}.png") for i in (1,2) if f"design_{i}.png" in files},
                "can_regenerate_materials": bool(not cfg.get("blocked_designs") and cfg.get("generation_mode") == "v22-complete-elevation" and "design_1.png" in files and "design_2.png" in files),
                "selected_skus": {str(i): [{"id": r["id"], "name": r["name"], "family": r["family"], "role": r.get("role", r["family"])} for r in cfg.get("direct_material_options", {}).get(str(i), [])] for i in (1, 2)},
                "stale_downstream": cfg.get("stale_downstream", {}),
                "revision": job.get("updated_at", 0), "seed": str(cfg.get("seed", "")), "preferences": {k: cfg.get(k) for k in
                  ("building_type", "subtype", "theme", "palette", "finish", "business_name")},
                "image_only": True}

    def list_projects(self):
        items = []
        for path in sorted(self.projects.iterdir(), reverse=True):
            if path.is_dir() and not path.is_symlink() and (path / "project.json").is_file():
                try:
                    cfg = read_json(path/"project.json")
                    job = read_json(path/"web_job.json")
                    label = prompts.BUILDING_SUBTYPES.get(cfg.get("building_type"),{}).get(cfg.get("subtype"),["Building"])[0]
                    theme = prompts.THEMES.get(cfg.get("building_type"),{}).get(cfg.get("theme"),["Design"])[0]
                    round_num = cfg.get("design_round",1)
                    title = f"{label} · {theme}" + (f" · Round {round_num}" if round_num>1 else "")
                    status = job.get("status","ready")
                    if status=="running" and self.active!=path.name:
                        status="interrupted"
                    if cfg.get("guided") and status=="complete" and not all(
                            (path/f"option_{i}.png").is_file() for i in (1,2)):
                        status="interrupted"
                        cfg["material_status"]="pending"
                    items.append(dict(id=path.name,title=title,status=status,selected=cfg.get("selected"),
                                      images_ready=all((path/f"option_{i}.png").is_file() for i in (1,2)),
                                      material_status=cfg.get("material_status","pending")))
                except (ValueError, KeyError, TypeError):
                    continue
        return {"projects": items, "active_project": self.active}

    def create(self, data):
        if not isinstance(data, dict) or not {"image", "preferences"} <= set(data) or set(data) - {"image", "preferences", "selected_skus", "random_case", "guided"}:
            raise ValueError("Upload a photo and choose your design settings")
        # An older cached client may still send the retired checkbox. Always run both passes.
        if type(data.get("guided", False)) is not bool:
            raise ValueError("Invalid legacy placement flag")
        prefs = validate_preferences(data["preferences"])
        raw = decode_upload(data["image"])
        with self.lock:
            if self.active:
                raise BusyError("A project is already generating. Wait for it to finish before starting another.")
            if self.prepare_catalog is not None:
                self.prepare_catalog()
            selected_skus = data.get("selected_skus")
            if "random_case" in data:
                if "selected_skus" in data:
                    raise ValueError("Choose a random combination or exact SKUs, not both")
                from . import pipeline as pipeline_mod
                if pipeline_mod.DEFAULT_PIPELINE != V18_PIPELINE or os.getenv("STUDIO_GENERATION_MODE", "v22") != "v22":
                    raise ValueError("Random material combinations require V22 mode")
                selected_skus = material_batch.random_creation_skus(data["random_case"], catalog_root=pipeline_mod.ROOT, seed=prefs["seed"])
            identity = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
            root = self.projects / identity
            try:
                with tempfile.TemporaryDirectory(dir=self.data) as temporary:
                    source = Path(temporary) / "upload"
                    source.write_bytes(raw)
                    create_project(root, source, selected_skus=selected_skus, **prefs)
            except Exception:
                if root.exists():
                    shutil.rmtree(root)  # Only the new, not-yet-accepted project created above.
                raise
            self._start(root, "images")
        return self.snapshot(identity)

    def prepare_video(self):
        """Local installations supply their own ComfyUI models."""

    def _queue_video(self, root, option, sha):
        showcase.select(root, option, sha)
        try:
            showcase.published(root, option, sha)
        except FileNotFoundError:
            self._start(root, "video", option=option, source_sha256=sha, retry=True)

    def video(self, identity, data):
        root = self.project(identity)
        if not isinstance(data, dict) or set(data) != {"option", "source_sha256"}:
            raise ValueError("Select one finished design for video.")
        with self.lock:
            if self.active:
                raise BusyError("Wait for the active job to finish.")
            self._queue_video(root, data["option"], data["source_sha256"])
        return self.snapshot(identity)

    def resume(self, identity):
        root = self.project(identity)
        with self.lock:
            if self.active:
                raise BusyError("A project is already generating")
            cfg, job = read_json(root / "project.json"), read_json(root / "web_job.json")
            if cfg.get("blocked_designs"):
                raise ValueError("A base design failed review. Generate a fresh pair from the saved photograph.")
            if job.get("operation") == "video":
                self._queue_video(root, job.get("option"), job.get("source_sha256"))
                return self.snapshot(identity)
            if job.get("export_only"):
                self._start(root, "export")
                return self.snapshot(identity)
            if cfg.get("guided"):
                job = {"operation":"images"}
            operation = job.get("operation", "images")
            if operation in ("report", "quotation"):
                operation = "images"
            if operation == "compare_materials":
                raise ValueError("Start a new comparison from the material comparison panel. Prior outputs are retained.")
            self._start(root, operation, retry=True, option=job.get("option") if operation == "regenerate_materials" else cfg.get("selected") or job.get("option"),
                        selected_skus=job.get("selected_skus") if operation == "regenerate_materials" else None,
                        surface_map=job.get("surface_map"),
                        seconds=job.get("seconds", cfg.get("video", {}).get("seconds", 12)),
                        movement=job.get("movement", cfg.get("video", {}).get("movement", "curve")),
                        new_video=job.get("new_video", False))
        return self.snapshot(identity)

    def regenerate_materials(self, identity, data):
        if not isinstance(data, dict) or set(data) - {"option", "selected_skus", "surface_map"}:
            raise ValueError("Invalid material regeneration request")
        option = data.get("option")
        if option is not None and option not in (1, 2):
            raise ValueError("Option must be 1 or 2")
        selected_skus = data.get("selected_skus")
        if selected_skus is not None and not isinstance(selected_skus, dict):
            raise ValueError("selected_skus must be an object")
        root = self.project(identity)
        with self.lock:
            if self.active:
                raise BusyError("A project is already generating. Wait for it to finish before regenerating materials.")
            mapping = data.get("surface_map")
            if mapping is not None:
                if type(option) is not int or not isinstance(mapping,dict) or len(json.dumps(mapping))>100000:
                    raise ValueError("Choose one design and supply a valid surface map")
                if mapping.get("base_sha256") != digest(root/f"design_{option}.png"):
                    raise ValueError("The base design changed. Reload the surface editor.")
            saved_cfg = read_json(root/"project.json")
            if saved_cfg.get("guided") and not all((root/f"option_{i}.png").is_file() for i in (1, 2)):
                raise ValueError("Resume this saved project to apply finishes automatically first.")
            if saved_cfg.get("blocked_designs"):
                raise ValueError("Generate a fresh pair before applying finishes.")
            self._start(root, "regenerate_materials", option=option, selected_skus=selected_skus, surface_map=mapping)
        return self.snapshot(identity)

    def compare_materials(self, identity, data):
        if not isinstance(data, dict) or set(data) - {"option", "seed", "selected_skus", "random_case"}:
            raise ValueError("Invalid comparison request")
        option, seed = data.get("option"), data.get("seed", 777)
        if type(option) is not int or option not in (1, 2) or type(seed) is not int or not 0 <= seed <= 2**53 - 1:
            raise ValueError("Choose design 1 or 2 and a valid integer seed")
        root = self.project(identity)
        with self.lock:
            if self.active:
                raise BusyError("A project is already generating")
            selected_skus = data.get("selected_skus")
            random_case = data.get("random_case")
            if "random_case" in data:
                if "selected_skus" in data:
                    raise ValueError("Choose a random test or exact SKUs, not both")
                selected_skus = material_batch.random_skus(random_case)
            material_batch.validate(root, option, selected_skus=selected_skus)
            self._start(root, "compare_materials", option=option, seed=seed, selected_skus=selected_skus, random_case=random_case)
        return self.snapshot(identity)

    def redesign(self, identity, data):
        if data != {}:
            raise ValueError("Refresh uses the saved questionnaire and a new random seed")
        with self.lock:
            if self.active:
                raise BusyError("A project is already generating. Wait for it to finish before refreshing.")
            previous = self.project(identity)
            cfg = read_json(previous / "project.json")
            family = cfg.get("design_family", identity)
            rounds = [1]
            for path in self.projects.iterdir():
                if path.is_dir() and not path.is_symlink():
                    saved = read_json(path / "project.json")
                    if saved.get("design_family", path.name) == family:
                        rounds.append(saved.get("design_round", 1))
            new_id = datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
            root = self.projects / new_id
            try:
                create_design_variation(root, previous, max(rounds) + 1)
            except Exception:
                if root.exists():
                    shutil.rmtree(root)  # Only this unstarted new round; previous results remain intact.
                raise
            self._start(root, "images")
        return self.snapshot(new_id)

    def _start(self, root, operation, **options):
        if operation not in ("images", "regenerate_materials", "compare_materials", "video", "export"):
            raise ValueError("Only image generation is supported")
        job = {"status": "running", "operation": operation, "stage": "Connecting to the image engine", **options}
        if operation == "video":
            job.update(stage="Preparing video for Design " + str(job["option"]))
        if operation == "export":
            job.update(stage="Rebuilding image ZIP", export_only=True)
        atomic_json(root / "web_job.json", job)
        self.worker = threading.Thread(target=self._run, args=(root, job), daemon=True)
        self.active = root.name
        try:
            self.worker.start()
        except Exception:
            self.active = None
            raise

    def _run(self, root, job):
        def stage(name):
            key = Path(name).stem
            job.update(stage=labels.get(key, "Finishing outputs"))
            atomic_json(root / "web_job.json", job)

        class BrowserPipeline(Pipeline):
            def progress(self, message):
                job.update(stage=message)
                atomic_json(root / "web_job.json", job)

            def execute(self, graph, name, video=False):
                stage(name)
                return super().execute(graph, name, video)

        try:
            labels = dict(project_stages(read_json(root / "project.json")))
            with gpu_lock(self.data):
                if job["operation"] == "video":
                    def video_progress(message):
                        job.update(stage=f"Design {job['option']} video · {message}")
                        atomic_json(root / "web_job.json", job)
                    showcase.generate(self, root, job, video_progress)
                    job.update(status="complete", stage="Your video is ready", error="")
                    return
                if job["operation"] == "export":
                    package_images(root)
                    job.update(status="complete", stage="Your results are ready", error="", export_only=False)
                    return
                projection = job["operation"] == "regenerate_materials" and job.get("surface_map") is not None
                spec = job.get("selected_skus")
                # A fully explicit reset copies the accepted bases locally.
                reset = (job["operation"] == "regenerate_materials" and isinstance(spec,dict)
                         and all(any(k in spec for k in group) for group in (
                             ("primary_wood","wood"),("primary_acp","solid","acp"),("primary_marble","marble")))
                         and all(v is None or v == "none" for v in spec.values()))
                if not (projection or reset):
                    job.update(stage="Preparing image engine and checking model files")
                    atomic_json(root / "web_job.json", job)
                backend = ComfyClient() if projection or reset else self.backend_factory()
                if job["operation"] == "compare_materials":
                    def comparison_progress(message):
                        job.update(stage=message)
                        atomic_json(root / "web_job.json", job)
                    material_batch.run(root, job["option"], backend, seed=job["seed"], progress=comparison_progress, selected_skus=job.get("selected_skus"), random_case=job.get("random_case"))
                    job.update(status="complete", stage="All selected material comparisons are ready", error="")
                    return
                pipeline = BrowserPipeline(root, backend, retry_failed=job.get("retry", False))
                if job["operation"] == "regenerate_materials":
                    if not (projection or reset):
                        backend.preflight(required_classes() + ["StudioPrecisionLoader", "StudioStageInput", "StudioSamplerInput", "RepeatLatentBatch", "StudioTelemetryImage"])
                    from .v22 import regenerate_materials
                    regenerate_materials(pipeline, option=job.get("option"), selected_skus=job.get("selected_skus"), surface_map=job.get("surface_map"))
                elif job["operation"] == "images":
                    backend.preflight(required_classes() + ["StudioPrecisionLoader", "StudioStageInput", "StudioSamplerInput", "RepeatLatentBatch", "StudioTelemetryImage"])
                    pipeline.prepare_options()
                else:
                    raise ValueError("Only image generation is supported")
                job.update(export_only=True, stage="Packaging image ZIP")
                atomic_json(root / "web_job.json", job)
                package_images(root)
                job.pop("export_only", None)
            job.update(status="complete", stage="Your results are ready", error="")
        except Exception as exc:
            message = str(exc)
            if "Connection" in message or "connect" in message.lower():
                message = ("Video engine unavailable. Your images are saved. Check the worker log before retrying."
                           if job["operation"] == "video" else
                           "Image engine unavailable. Check the worker startup log and model volume before retrying.")
            job.update(status="failed", error=message[:1200])
            print(f"Project {root.name}: {type(exc).__name__}: {exc}", flush=True)
        finally:
            job["updated_at"] = time.time()
            try:
                atomic_json(root / "web_job.json", job)
            finally:
                with self.lock:
                    self.active = None


def make_handler(manager, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Access token stays out of request logs.

        def write_headers(self, status, mime, size, download=None, extra=None):
            self.send_response(status)
            if getattr(self, "submission_id", None):
                self.send_header("X-Studio-Request-Id", self.submission_id)
                print(f"[ALEX] Create {self.submission_id} HTTP {status} after "
                      f"{time.monotonic()-self.submission_start:.2f}s", flush=True)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{download}"')
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()

        def send_json(self, value, status=200):
            raw = json.dumps(value).encode()
            self.write_headers(status, "application/json; charset=utf-8", len(raw))
            self.wfile.write(raw)

        def route(self):
            route = unquote(urlsplit(self.path).path)
            if not token:
                return route.lstrip("/")
            prefix = "/" + token + "/"
            if route == "/" + token:
                return ""
            if not route.startswith(prefix):
                raise FileNotFoundError("Page not found")
            return route[len(prefix):]

        def send_file(self, path, mime=None):
            if path.is_symlink() or not path.is_file():
                raise FileNotFoundError("File not found")
            mime = mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            with path.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                first, last, status, extra = 0, size - 1, 200, {}
                if path.suffix == ".mp4":
                    extra["Accept-Ranges"] = "bytes"
                    requested = self.headers.get("Range")
                    if requested:
                        match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
                        if match and any(match.groups()):
                            left, right = match.groups()
                            first = int(left) if left else max(0, size - int(right))
                            last = min(int(right), size - 1) if left and right else size - 1
                        if not match or not any(match.groups()) or not 0 <= first <= last < size:
                            self.write_headers(416, mime, 0, extra={"Content-Range": f"bytes */{size}"})
                            return
                        status = 206
                        extra["Content-Range"] = f"bytes {first}-{last}/{size}"
                count = last - first + 1
                self.write_headers(status, mime, count, path.name if path.suffix == ".zip" else None, extra)
                stream.seek(first)
                while count > 0:
                    chunk = stream.read(min(count, 1024 * 1024))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    count -= len(chunk)

        def do_GET(self):
            try:
                raw_path = unquote(urlsplit(self.path).path)
                if raw_path == "/favicon.ico":
                    return self.write_headers(204, "image/x-icon", 0)
                if raw_path in ("/ping", getattr(manager,"health_path","/ping")):
                    if not getattr(manager, "serverless_ready", True):
                        self.write_headers(204, "text/plain; charset=utf-8", 0)
                        return
                    return self.send_json({"status":"healthy","service":"studio","version":(ROOT/"VERSION").read_text().strip()},200)
                if token and raw_path == "/" + token:
                    return self.write_headers(307, "text/plain", 0, extra={"Location": "/" + quote(token, safe="") + "/"})
                route = self.route()
                if route == "ping":
                    return self.send_json({"status":"healthy","service":"studio","version":(ROOT/"VERSION").read_text().strip()},200)
                if route == "" or route in ASSETS:
                    name = route or "index.html"
                    return self.send_file(ROOT / "web" / name, ASSETS[name])
                if route == "catalog":
                    data = catalogue(questionnaire(manager)["catalog"])
                    self.write_headers(200, "text/html; charset=utf-8", len(data))
                    self.wfile.write(data)
                    return
                if route in CATALOG_IMAGES:
                    return self.send_file(ROOT / "products" / route)
                if route == "api/schema":
                    schema = questionnaire(manager)
                    schema["can_load_catalog"] = bool(getattr(manager,"prepare_catalog",None) and
                        os.getenv("DOWNLOAD_GDRIVE_PRODUCTS","1")=="1")
                    schema["storage_blocked"] = getattr(manager,"storage_blocked",lambda:False)()
                    schema["catalog_download_pending"] = (
                        getattr(manager, "prepare_catalog", None) is not None
                        and not any(schema["catalog"].values())
                        and os.getenv("DOWNLOAD_GDRIVE_PRODUCTS", "1") == "1"
                    )
                    return self.send_json(schema)
                match = re.fullmatch(r"api/swatches/([a-f0-9]{32})\.webp",route)
                if match:
                    from . import pipeline as pipeline_mod
                    from .swatch_gallery import preview
                    image = preview(pipeline_mod.ROOT,getattr(manager,"swatches",{}),match[1])
                    self.write_headers(200,"image/webp",len(image))
                    self.wfile.write(image)
                    return
                if route == "api/health":
                    return self.send_json(manager.health())
                if route == "api/projects":
                    return self.send_json(manager.list_projects())
                parts = route.split("/")
                if len(parts) == 3 and parts[:2] == ["api", "projects"]:
                    try:
                        return self.send_json(manager.snapshot(parts[2]))
                    except FileNotFoundError:
                        return self.send_json({"code":"project_unavailable","error":
                            "This worker cannot find the project. Check the original volume and data path, then reopen it from Saved projects."},404)
                if len(parts) == 4 and parts[0] == "material-comparisons":
                    return self.send_file(material_batch.public_file(manager.project(parts[1]), parts[2], parts[3]))
                if (len(parts) == 5 and parts[0] == "files" and parts[2] == "video"
                        and parts[3] in ("1", "2") and re.fullmatch(r"[0-9a-f]{64}\.mp4", parts[4])):
                    try:
                        movie = showcase.published(manager.project(parts[1]), int(parts[3]), parts[4][:-4])
                    except (OSError, ValueError):
                        raise FileNotFoundError("Video not available")
                    return self.send_file(movie, "video/mp4")
                if len(parts) == 3 and parts[0] == "files" and parts[2] in FILES:
                    if parts[2] not in manager.snapshot(parts[1])["files"]:
                        raise FileNotFoundError("File is not ready")
                    return self.send_file(manager.project(parts[1]) / parts[2])
                raise FileNotFoundError("Page not found")
            except (FileNotFoundError, ValueError) as exc:
                if raw_path.endswith("/api/schema") and isinstance(exc,ValueError):
                    return self.send_json({"error":str(exc)},400)
                self.send_json({"error": "Page not found"}, 404)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            self.submission_id = None
            try:
                route = self.route()
                if route == "api/projects":
                    self.submission_id = uuid.uuid4().hex[:12]
                    self.submission_start = time.monotonic()
                    print(f"[ALEX] Create {self.submission_id} received", flush=True)
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json" or self.headers.get("X-Studio-Request") != "1":
                    return self.send_json({"error": "Use the studio form to submit requests"}, 403)
                origin = self.headers.get("Origin")
                origin_host = urlsplit(origin).netloc if origin else None
                allowed_hosts = {self.headers.get("Host"), self.headers.get("X-Forwarded-Host"), manager.public_host}
                if origin_host and origin_host not in allowed_hosts and not origin_host.endswith((".runpod.ai", ".runpod.net")):
                    return self.send_json({"error": "Request origin does not match this studio"}, 403)
                if getattr(manager,"storage_blocked",lambda:False)():
                    self.close_connection = True
                    return self.send_json({"error":"Project storage unavailable. Attach the Runpod volume and check DATA_DIR before starting a job."},503)
                if not self.headers.get("Content-Length"):
                    return self.send_json({"error": "Upload length missing. Check the forwarding proxy."}, 411)
                length = int(self.headers["Content-Length"])
                if not 0 < length <= MAX_BODY:
                    return self.send_json({"error": "Request is too large; images must be at most 12 MB"}, 413)
                self.connection.settimeout(30)
                raw = self.rfile.read(length)
                if len(raw) != length:
                    return self.send_json({"error": "Upload interrupted before the full photo arrived."}, 400)
                data = json.loads(raw)
                del raw
                if route == "api/catalog/load":
                    if data != {} or not manager.prepare_catalog:
                        raise ValueError("Catalogue download is unavailable")
                    with manager.lock:
                        if manager.active:
                            raise BusyError("Wait for the current design to finish.")
                        manager.prepare_catalog(refresh=True)
                        return self.send_json(questionnaire(manager))
                if route == "api/projects":
                    return self.send_json(manager.create(data), 201)
                parts = route.split("/")
                if len(parts) == 4 and parts[:2] == ["api", "projects"]:
                    if parts[3] == "video":
                        return self.send_json(manager.video(parts[2], data), 202)
                    if parts[3] == "aligned-copy":
                        from .alignment import export_alignment
                        if length > 1024 or not isinstance(data, dict):
                            raise ValueError("Expected a design and two image hashes.")
                        option = data.get("option")
                        with manager.lock:
                            if manager.active:
                                raise BusyError("Wait for generation to finish.")
                            raw = export_alignment(manager.project(parts[2]), option,
                                                   data.get("base_hash"), data.get("result_hash"))
                        self.write_headers(200, "image/png", len(raw), f"option_{option}_aligned.png")
                        self.wfile.write(raw)
                        return
                    if parts[3] == "touchup":
                        from .regional_render import corrected_copy
                        if length > 100000 or not isinstance(data, dict):
                            raise ValueError("Expected a small panel map.")
                        option = data.get("option")
                        with manager.lock:
                            if manager.active:
                                raise BusyError("Wait for the active generation to finish.")
                            raw = corrected_copy(manager.project(parts[2]), option, data.get("surface_map"))
                        self.write_headers(200, "image/png", len(raw), f"option_{option}_corrected.png")
                        self.wfile.write(raw)
                        return
                    if parts[3] == "resume" and data == {}:
                        return self.send_json(manager.resume(parts[2]), 202)
                    if parts[3] == "redesign":
                        return self.send_json(manager.redesign(parts[2], data), 202)
                    if parts[3] == "regenerate-materials":
                        return self.send_json(manager.regenerate_materials(parts[2], data), 202)
                    if parts[3] == "compare-materials":
                        return self.send_json(manager.compare_materials(parts[2], data), 202)
                raise FileNotFoundError("Action not found")
            except BusyError as exc:
                self.send_json({"error": str(exc)}, 409)
            except FileNotFoundError as exc:
                msg = str(exc) if str(exc) else "Project not found"
                if getattr(exc, "filename", None):
                    msg = f"Missing required file: {Path(exc.filename).name}"
                self.send_json({"error": msg}, 404)
            except (ValueError, TypeError, KeyError, TimeoutError) as exc:
                self.send_json({"error": str(exc) or "Invalid request"}, 400)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as exc:
                print(f"Web request failed: {exc}", flush=True)
                self.send_json({"error": "The request could not be saved. Check the Pod log and try again."}, 500)
    return Handler
