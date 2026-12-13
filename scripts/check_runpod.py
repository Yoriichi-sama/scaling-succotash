"""Launch both real HTTP entrypoints on loopback without GPU/downloads. Run from repo root."""
import json
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT=Path(__file__).resolve().parents[1]
http=build_opener(ProxyHandler({}))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]


def smoke(entry):
    app=free_port()
    check=free_port()
    while app==check:
        check=free_port()
    with tempfile.TemporaryDirectory() as tmp:
        env=dict(os.environ,DATA_DIR=tmp,PORT=str(app),PORT_HEALTH=str(check),HEALTH_CHECK_PATH="/ping",
                 SERVERLESS_MODE="http",STUDIO_TOKEN="",STUDIO_REQUIRE_VOLUME="0",STUDIO_BIND="127.0.0.1",
                 DOWNLOAD_MODELS="0",DOWNLOAD_GDRIVE_PRODUCTS="0")
        def get(port,path):
            with http.open(f"http://127.0.0.1:{port}{path}",timeout=3) as response:
                assert response.status==200
                return response.read()
        command=[sys.executable,"-u",str(ROOT/entry)]
        # Test the actual Docker entrypoint on the Linux builder, including its environment.
        if entry=="serverless_handler.py" and Path("/bin/bash").exists() and (ROOT/".venv/bin/python").is_file():
            command=["/bin/bash",str(ROOT/"docker_entrypoint.sh")]
        worker=subprocess.Popen(command,cwd=ROOT,env=env)
        try:
            deadline=time.monotonic()+25
            while True:
                if worker.poll() is not None:
                    raise RuntimeError(f"{entry} exited early with {worker.returncode}")
                try:
                    get(check,"/ping")
                    break
                except OSError:
                    if time.monotonic()>=deadline:
                        raise
                    time.sleep(.15)
            get(app,"/ping")
            page=get(app,"/")
            if entry.startswith("scripts/"):
                assert json.loads(page)["http"]=="ready"
            else:
                assert b"ALEX" in page
                js=get(app,"/app.js")
                assert b"pollActiveJob" in js and b"submitProject" in js
                schema=json.loads(get(app,"/api/schema"))
                assert isinstance(schema["catalog"],dict)
                assert schema["catalog_download_pending"] is False
                assert json.loads(get(app,"/api/health"))["version"] == (ROOT/"VERSION").read_text().strip()
                for _ in range(3):
                    assert json.loads(get(app,"/api/health"))["engine"]=="idle"
                assert json.loads(get(app,"/api/projects"))["projects"]==[]
                assert not (Path(tmp)/"models").exists()
            print(entry, "PASS on separate application and health ports",flush=True)
        finally:
            if worker.poll() is None:
                worker.terminate()
            worker.wait(timeout=10)


if __name__=="__main__":
    smoke("scripts/runpod_probe.py")
    smoke("serverless_handler.py")
