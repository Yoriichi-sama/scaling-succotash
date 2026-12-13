#!/usr/bin/env python3
"""Launch the private browser workspace and optional Cloudflare URL."""
import argparse
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit

from studio.preview import Preview
from studio.webapp import StudioManager, make_handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    default_port = int(os.getenv("PORT", os.getenv("PREVIEW_PORT", "8765")))
    parser.add_argument("--host", default=os.getenv("HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=default_port)
    parser.add_argument("--no-tunnel", action="store_true", help="Use local access, RunPod HTTP proxy, or Load Balancer")
    parser.add_argument("--root-path", action="store_true", help="Serve directly at / without a random URL token (for RunPod HTTP proxy / Serverless Load Balancer)")
    parser.add_argument("--public-url", default=os.getenv("PREVIEW_PUBLIC_URL"))
    args = parser.parse_args()
    base_vol = "/runpod-volume" if Path("/runpod-volume").is_dir() and not Path("/workspace").is_dir() else "/workspace"
    data = Path(os.getenv("DATA_DIR", f"{base_vol}/elevation-data")).resolve()
    manager = StudioManager(data)
    token = "" if (args.root_path or os.getenv("STUDIO_ROOT_PATH", "0") == "1") else os.getenv("STUDIO_TOKEN")
    server = Preview(data / "web", args.port, args.public_url, not args.no_tunnel and token != "",
                     handler_factory=lambda _, tok: make_handler(manager, tok),
                     host=args.host, token=token)
    try:
        url = server.start()
        manager.public_host = urlsplit(url).netloc
        print("\nOpen your private studio:", url, flush=True)
        print("Upload, answer the questions and choose your designs in the browser.", flush=True)
        print("Keep this process and start.sh running. This private link can start GPU jobs.", flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\nStudio closed. Saved projects can be resumed after restarting.", flush=True)
    finally:
        server.close()


if __name__ == "__main__":
    main()
