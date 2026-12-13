#!/usr/bin/env python3
"""RunPod Load Balancing Studio or Queue worker. Defer all model work to a real job."""
from __future__ import annotations

import base64
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    print("[ALEX] Python entrypoint running. Importing Studio...",flush=True)

from studio.comfy import ComfyClient
from studio.pipeline import Pipeline, create_project
from studio.storage import gpu_lock, load_active_catalog
from studio.v22 import regenerate_materials
from studio.webapp import StudioManager, decode_upload, make_handler, package_images, validate_preferences
from studio.workflows import required_classes


def resolve_data_dir() -> Path:
    if os.getenv("DATA_DIR"):
        return Path(os.environ["DATA_DIR"]).resolve()
    if Path("/runpod-volume").is_dir():
        return Path("/runpod-volume/elevation-data").resolve()
    return Path("/workspace/elevation-data").resolve()


def resolve_comfy_dir() -> Path:
    if os.getenv("COMFYUI_DIR"):
        return Path(os.environ["COMFYUI_DIR"]).resolve()
    if Path("/opt/elevation-comfy").is_dir():
        return Path("/opt/elevation-comfy").resolve()
    if Path("/runpod-volume/elevation-comfy").is_dir():
        return Path("/runpod-volume/elevation-comfy").resolve()
    return Path("/workspace/elevation-comfy").resolve()


_COMFY_PROC: subprocess.Popen | None = None
_COMFY_LOCK = threading.Lock()
_PRODUCTS_LOCK = threading.Lock()


def ensure_catalog(*,refresh=False):
    """Only retry product installation when an actual request needs a missing catalogue."""
    from studio import pipeline as pipeline_mod
    with _PRODUCTS_LOCK:
        catalog = load_active_catalog(pipeline_mod.ROOT)
        if (any(catalog.values()) and not refresh) or os.getenv("DOWNLOAD_GDRIVE_PRODUCTS", "1") != "1":
            return catalog
        print("[ALEX] Preparing requested catalogue download.", flush=True)
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts/download_products.py")],
                           check=True,timeout=int(os.getenv("CATALOG_TIMEOUT","150")))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ValueError("Product catalogue unavailable. Check the Drive download or install products in the image.") from exc
        return load_active_catalog(pipeline_mod.ROOT)


def engine_url():
    return os.getenv("COMFYUI_URL") or "http://127.0.0.1:" + str(int(os.getenv("COMFYUI_PORT","8188")))


def ensure_models_and_comfy() -> ComfyClient:
    """Called inside the job lock. Never called from a health or list request."""
    global _COMFY_PROC
    with _COMFY_LOCK:
        data_dir = resolve_data_dir()
        comfy_dir = resolve_comfy_dir()
        os.environ["DATA_DIR"] = str(data_dir)
        os.environ["COMFYUI_DIR"] = str(comfy_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        print("[ALEX] Checking image engine for requested job.", flush=True)
        client = ComfyClient(engine_url(), int(os.getenv("STAGE_TIMEOUT","7200")),data_dir)
        nodes = required_classes() + ["StudioPrecisionLoader","StudioStageInput",
                                      "StudioSamplerInput","RepeatLatentBatch","StudioTelemetryImage"]
        try:
            client.json("GET", "/system_stats")
        except Exception:
            pass
        else:
            client.preflight(nodes)
            return client
        if _COMFY_PROC is None or _COMFY_PROC.poll() is not None:
            if not (comfy_dir/"main.py").is_file():
                raise RuntimeError("ComfyUI missing from COMFYUI_DIR. Check the deployed image.")
            if os.getenv("DOWNLOAD_MODELS", "1") == "1":
                print("[ALEX] Verifying model volume, downloading missing weights only.",flush=True)
                try:
                    subprocess.run([sys.executable,str(ROOT/"scripts/download_models.py")],
                                   check=True,timeout=int(os.getenv("MODEL_DOWNLOAD_TIMEOUT","3600")))
                except (subprocess.TimeoutExpired,subprocess.CalledProcessError) as exc:
                    raise RuntimeError("Model setup failed. Check disk space, cache, Hugging Face access and worker logs.") from exc
            print("[ALEX] Starting ComfyUI. Engine output follows.",flush=True)
            _COMFY_PROC = subprocess.Popen([sys.executable,"-u",str(ROOT/"scripts/start_comfy.py")])
        reason = "no response"
        deadline = time.monotonic()+int(os.getenv("COMFY_STARTUP_TIMEOUT","300"))
        while time.monotonic()<deadline:
            if _COMFY_PROC.poll() is not None:
                raise RuntimeError(f"ComfyUI exited during startup (exit {_COMFY_PROC.returncode}). Check worker logs above.")
            try:
                client.preflight(nodes)
                print("[ALEX] ComfyUI preflight passed.",flush=True)
                return client
            except Exception as exc:
                reason = str(exc)
                if reason.startswith("Missing ComfyUI nodes"):
                    raise
                time.sleep(2)
        raise RuntimeError(f"ComfyUI startup timeout. Last preflight error: {reason[:400]}")


def health_path():
    path=os.getenv("HEALTH_CHECK_PATH") or "/ping"
    if not path.startswith("/") or path in ("/","/api/health") or "?" in path:
        raise ValueError("Use /ping or another dedicated absolute HEALTH_CHECK_PATH")
    return path


class StudioServer(ThreadingHTTPServer):
    daemon_threads = True
    health_listener = None

    def shutdown(self):
        if self.health_listener:
            self.health_listener.shutdown()
        super().shutdown()

    def server_close(self):
        if self.health_listener:
            self.health_listener.server_close()
        super().server_close()


def volume_mounted(data_dir):
    # A directory made by mkdir is not proof of a volume. Check Linux mount metadata too.
    root = Path("/runpod-volume")
    if not Path(data_dir).resolve().is_relative_to(root.resolve()) or not root.is_dir():
        return False
    if root.is_mount():
        return True
    try:
        with Path("/proc/self/mountinfo").open(encoding="utf-8",errors="replace") as stream:
            return any(len(parts)>4 and parts[4]==str(root) for parts in map(str.split,stream))
    except OSError:
        return False


class ServerlessStudio(StudioManager):
    def __init__(self, data_dir):
        super().__init__(data_dir, backend_factory=self.start_engine, prepare_catalog=ensure_catalog)
        self.engine = "idle"
        self.engine_error = ""
        self.health_path = health_path()
        self.instance = uuid.uuid4().hex[:10]
        print(f"[ALEX] Session {self.instance} project storage={self.storage_status()}", flush=True)

    def storage_status(self):
        return "runpod-volume" if volume_mounted(self.data) else "unverified"

    def storage_blocked(self):
        return os.getenv("STUDIO_REQUIRE_VOLUME","0")=="1" and not volume_mounted(self.data)

    def prepare_video(self):
        if os.getenv("DOWNLOAD_WAN_MODELS", os.getenv("DOWNLOAD_MODELS", "1")) == "1":
            try:
                subprocess.run([sys.executable, str(ROOT/"scripts/download_models.py"), "--wan"],
                    check=True, timeout=int(os.getenv("MODEL_DOWNLOAD_TIMEOUT", "3600")))
            except (OSError, subprocess.SubprocessError) as exc:
                raise RuntimeError("Wan setup failed. Check free disk space, model access and worker logs. Your images are saved.") from exc

    def start_engine(self):
        self.engine = "starting"
        self.engine_error = ""
        try:
            client = ensure_models_and_comfy()
        except Exception as exc:
            self.engine = "failed"
            self.engine_error = type(exc).__name__
            print(f"[ALEX] Engine startup failed: {exc}",flush=True)
            raise
        self.engine = "ready"
        return client

    def health(self):
        if self.engine == "ready" and _COMFY_PROC is not None and _COMFY_PROC.poll() is not None:
            self.engine = "stopped"
        return {"online":self.engine=="ready","engine":self.engine,"active_project":self.active,
                "storage":self.storage_status(), "storage_blocked":self.storage_blocked(),
                "instance":self.instance, "engine_error":self.engine_error,"version":(ROOT/"VERSION").read_text().strip()}

def start_inner_web_server(port=None, token=""):
    """A healthy web process can serve Studio before any expensive job starts."""
    listen_port=int(port if port is not None else os.getenv("PORT") or os.getenv("PREVIEW_PORT") or "8765")
    hport=int(os.getenv("PORT_HEALTH") or listen_port)
    bind=os.getenv("STUDIO_BIND","0.0.0.0")
    print(f"[ALEX] HTTP boot. PORT={listen_port} PORT_HEALTH={hport} probe={health_path()}", flush=True)
    manager=ServerlessStudio(resolve_data_dir())
    server=StudioServer((bind,listen_port),make_handler(manager,token))
    try:
        if hport != listen_port:
            class HealthOnly(BaseHTTPRequestHandler):
                def do_GET(self):
                    if self.path.split("?",1)[0] not in ("/ping",manager.health_path):
                        return self.send_error(404)
                    self.send_response(200)
                    self.send_header("Content-Length","0")
                    self.end_headers()
                def log_message(self,*args):
                    pass
            server.health_listener=ThreadingHTTPServer((bind,hport), HealthOnly)
            threading.Thread(target=server.health_listener.serve_forever,daemon=True).start()
        threading.Thread(target=server.serve_forever,daemon=True).start()
    except BaseException:
        server.server_close()
        raise
    print("[ALEX] HTTP ready. Engine idle. No checkpoint loading until a generation request.",flush=True)
    return server,manager


def _encode_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return base64.b64encode(path.read_bytes()).decode("ascii")


def checked_project(projects_dir, project_id):
    import re
    if not isinstance(project_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,80}", project_id):
        raise ValueError("Invalid project ID")
    root = projects_dir.resolve()
    target = (root / project_id).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Invalid project path")
    return target


def handler(job: dict) -> dict:
    """RunPod Serverless queue handler executing the V22 pipeline."""
    job_input = job.get("input") or {}
    action = job_input.get("action", "generate")
    if action not in ("generate", "resume", "regenerate_materials", "health"):
        raise ValueError("Image-only endpoint: unsupported action")
    data_dir = resolve_data_dir()
    projects_dir = data_dir / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)

    include_base64 = bool(job_input.get("return_base64", False))

    if action == "health":
        return {"status":"ok","engine":"not_probed","version":(ROOT/"VERSION").read_text().strip(),
                "catalog_counts":{k:len(v) for k,v in load_active_catalog(ROOT).items()}}
    with gpu_lock(data_dir):
        if action in ("regenerate_materials", "resume"):
            project_id = job_input.get("project_id")
            if not project_id:
                raise ValueError("project_id is required for action=" + action)
            project_root = checked_project(projects_dir, project_id)
            if not (project_root / "project.json").is_file():
                raise FileNotFoundError(f"Project not found: {project_id}")
        else:
            image_b64 = job_input.get("image")
            if not image_b64:
                raise ValueError("Provide base64 building photo in input.image")
            raw_image = decode_upload(image_b64)
            prefs = validate_preferences(job_input.get("preferences") or {})
            project_id = job_input.get("project_id") or (
                datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
            )
            project_root = checked_project(projects_dir, project_id)
            source_path = data_dir / f"upload_{uuid.uuid4().hex}.png"
            try:
                ensure_catalog()
                source_path.write_bytes(raw_image)
                from studio.material_batch import random_creation_skus
                selected = job_input.get("selected_skus")
                if "random_case" in job_input:
                    if selected is not None:
                        raise ValueError("Choose random_case or selected_skus, not both")
                    selected = random_creation_skus(job_input["random_case"], catalog_root=ROOT, seed=prefs["seed"])
                create_project(project_root, source_path, selected_skus=selected, **prefs)
            finally:
                source_path.unlink(missing_ok=True)

        client = ensure_models_and_comfy()
        pipeline = Pipeline(project_root, client, retry_failed=bool(job_input.get("retry_failed", False)))

        if action in ("generate", "resume"):
            pipeline.prepare_options()
            package_images(project_root)

        if action == "regenerate_materials":
            regenerate_materials(pipeline, option=job_input.get("option"), selected_skus=job_input.get("selected_skus"))
            package_images(project_root)

        cfg = json.loads((project_root / "project.json").read_text(encoding="utf-8"))
        response = {
            "project_id": project_root.name,
            "project_dir": str(project_root),
            "version": cfg.get("version"),
            "status": cfg.get("status"),
            "material_status": cfg.get("material_status"),
            "material_reviews": cfg.get("material_reviews", {}),
            "quality_warnings": cfg.get("quality_warnings", []),
            "last_material_attempt": cfg.get("last_material_attempt"),
            "material_revision": cfg.get("material_revision", 1),
            "selected": cfg.get("selected"),
            "selected_skus": {
                str(i): [
                    {"id": r["id"], "name": r["name"], "family": r["family"], "role": r.get("role", r["family"])}
                    for r in cfg.get("direct_material_options", {}).get(str(i), [])
                ]
                for i in (1, 2)
            },
            "files": sorted(p.name for p in project_root.iterdir() if p.is_file() and p.name in {"original.png", "cleaned.png", "design_1.png", "design_2.png", "option_1.png", "option_2.png", "images.zip"}),
        }
        if include_base64:
            response["base64_files"] = {
                name: _encode_file(project_root / name)
                for name in (
                    "cleaned.png",
                    "design_1.png",
                    "design_2.png",
                    "option_1.png",
                    "option_2.png",
                )
                if (project_root / name).is_file()
            }
        return response


def main():
    mode = os.getenv("SERVERLESS_MODE","auto").strip().lower()
    if mode == "auto":
        mode = "queue" if os.getenv("RUNPOD_WEBHOOK_GET_JOB") else "http"
    print(f"[ALEX] Version {(ROOT/'VERSION').read_text().strip()} mode={mode}",flush=True)
    if mode == "queue":
        import runpod
        print("[ALEX] Registering queue handler. No preview or competing health listener.",flush=True)
        runpod.serverless.start({"handler":handler})
    elif mode == "http":
        server, _ = start_inner_web_server(token=os.getenv("STUDIO_TOKEN",""))
        try:
            threading.Event().wait()
        finally:
            server.shutdown()
            server.server_close()
    else:
        raise ValueError("SERVERLESS_MODE must be http, queue or auto")


if __name__ == "__main__":
    main()
