"""Read-only, token-protected project preview and temporary Cloudflare Tunnel."""
import html
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .storage import ROOT, saved_design_files

ALLOWED = {"original.png", "cleaned.png", "design_1.png", "design_2.png", "reference_1.png", "reference_2.png", "option_1.png", "option_2.png",
           "selected.png", "showcase.mp4", "deliverables.zip", "wood_reference.png", "marble_reference.png"}
ALLOWED.update(f"{kind}_reference_{i:02d}.png" for kind in ("wood", "marble", "acp")
               for i in range(1, 129))
ALLOWED.update(f"custom_{opt}_{kind}_{i:02d}.png" for opt in (1, 2) for kind in ("wood", "marble", "acp")
               for i in range(1, 16))
ALLOWED.add("acp_reference.png")
ALLOWED.update({'images.zip','cleaned_building.png','design_option_1.png','design_option_2.png','final_option_1.png','final_option_2.png','selected_final.png','showcase_forward.mp4','showcase_reverse.mp4','showcase_combined.mp4'})
ALLOWED = {name for name in ALLOWED if name.endswith(".png") or name == "images.zip"}


def gallery(project):
    cards = []
    designs = saved_design_files(project)
    for title, name in (("Original", "original.png"), ("Cleaned", "cleaned.png"),
                        ("Design 1 · Before materials", "design_1.png"), ("Design 2 · Before materials", "design_2.png"),
                        ("Reference design 1", "reference_1.png"), ("Option 1 · Your products", "option_1.png"),
                        ("Reference design 2", "reference_2.png"), ("Option 2 · Your products", "option_2.png")):
        if name.startswith('design_') and name not in designs:
            continue
        if (project / name).is_file():
            cards.append(f'<article><h2>{title}</h2><a href="{name}" target="_blank"><img src="{name}" alt="{title}"></a></article>')
    if not cards:
        cards.append('<p>Images will appear here when ready. Refresh this page after generation.</p>')
    download = '<p><a class="button" href="images.zip">Download both final images</a></p>' if (project/'images.zip').is_file() else ''
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Front elevation options</title><style>
body{{font:16px system-ui;background:#f6f4ef;color:#202521;margin:0 auto;max-width:1200px;padding:36px 20px}}h1{{font-size:32px;margin-bottom:8px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:20px}}article{{background:white;padding:16px;border-radius:12px}}
img,video{{width:100%;max-height:720px;object-fit:contain}}a{{color:#185d49}}.button{{display:inline-block;background:#185d49;color:white;padding:14px 20px;border-radius:8px}}
.small{{color:#56625a}}nav{{margin:24px 0}}h2{{font-size:20px}}</style>
<h1>Your front elevation options</h1><p class="small">{html.escape(project.name)}</p>
<p>Compare the two finished designs, with the selected finishes. Check the building shape, openings and camera angle against the cleaned photo.</p>
<nav><a href="catalog">View wood, Solid Colour and marble catalogue</a></nav><div class="grid">{''.join(cards)}</div>{download}
</html>'''.encode()


CATALOG_IMAGES = {"wood_catalog.png", "marble_catalog.png", "acp_catalog.png"}


def catalogue(choices=None):
    from .swatch_gallery import LABELS
    if choices is None:
        from .storage import load_active_catalog
        choices = {k:[dict(label=r["id"]+" · "+r["name"]) for r in rows]
                   for k,rows in load_active_catalog(ROOT).items()}
    sections = []
    for family,title in LABELS.items():
        cards = []
        for item in choices.get(family,[]):
            photos = ''.join(f'<img loading="lazy" src="{html.escape(url)}" alt="">' for url in item.get("previews",[]))
            cards.append(f'<figure><div>{photos}</div><figcaption>{html.escape(item["label"])}</figcaption></figure>')
        sections.append(f'<h2>{title} ({len(cards)})</h2><section>{"".join(cards) or "No sheets loaded."}</section>')
    return f'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ACP finishes</title><link rel="stylesheet" href="catalog.css"><main>
<a href="./">Back to Studio</a><h1>ACP finishes</h1>
<p>Select a combination and choose your swatches in Studio. The original files supply the model.</p>
{"".join(sections)}</main></html>'''.encode("utf-8")


def make_handler(project, token):
    project = Path(project)
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Do not write access-token URLs to logs.

        def do_GET(self):
            route = unquote(urlsplit(self.path).path)
            base = "/" + token + "/"
            if not route.startswith(base):
                self.send_error(404)
                return
            name = route[len(base):]
            if name in ("", "catalog"):
                data = gallery(project) if not name else catalogue()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)
                return
            if name in CATALOG_IMAGES:
                path = ROOT / "products" / name
            elif name == "catalog.css":
                path = ROOT / "web" / name
            elif name in ALLOWED:
                if name in ('design_1.png', 'design_2.png') and name not in saved_design_files(project):
                    self.send_error(404)
                    return
                path = project / name
            else:
                self.send_error(404)
                return
            if not path.is_file():
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if name.endswith(".zip"):
                self.send_header("Content-Disposition", 'attachment; filename="elevation-deliverables.zip"')
            self.end_headers()
            try:
                with path.open("rb") as source:
                    shutil.copyfileobj(source, self.wfile)
            except (BrokenPipeError, ConnectionResetError):
                pass
    return Handler


class Preview:
    def __init__(self, project, port=8765, public_url=None, tunnel=True, handler_factory=None, host="127.0.0.1", token=None):
        self.project = Path(project)
        self.port = port
        self.host = host
        self.token = secrets.token_urlsafe(32) if token is None else token
        self.public_url = public_url
        self.use_tunnel = tunnel and not public_url
        self.server = None
        self.process = None
        self.thread = None
        self.handler_factory = handler_factory or make_handler

    def start(self):
        self.project.mkdir(parents=True, exist_ok=True)
        self.server = ThreadingHTTPServer((self.host, self.port), self.handler_factory(self.project, self.token))
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if self.use_tunnel:
            command = shutil.which("cloudflared") or str(ROOT / "bin" / "cloudflared")
            if not Path(command).is_file():
                self.close()
                raise RuntimeError("cloudflared is missing. Run setup.sh, or use --no-tunnel with an SSH port forward.")
            log_path = self.project / "cloudflared.log"
            log = log_path.open("w")
            self.process = subprocess.Popen([command, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"],
                                            stdout=log, stderr=subprocess.STDOUT)
            log.close()
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if self.process.poll() is not None:
                    self.close()
                    raise RuntimeError(f"Cloudflare Tunnel exited. See {log_path}")
                matches = re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com", log_path.read_text(errors="replace"))
                if matches:
                    self.public_url = matches[-1]
                    break
                time.sleep(0.5)
            else:
                self.close()
                raise RuntimeError(f"Cloudflare Tunnel did not return a URL. See {log_path}")
                base = self.public_url or f"http://{self.host}:{self.port}"
        return (base.rstrip("/") + "/" + self.token + "/") if self.token else (base.rstrip("/") + "/")

    def close(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None
