"""Local ComfyUI transport with resumable, explicit job checkpoints."""
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests
from PIL import Image
from .storage import atomic_json, digest


class ComfyClient:
    def __init__(self, url="http://127.0.0.1:8188", timeout=7200, data_dir=None):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.release_between_jobs = True
        self.data_dir = Path(data_dir).resolve() if data_dir else None

    def request(self, method, route, **kwargs):
        response = self.session.request(method, self.url + route, timeout=(10, 60), **kwargs)
        if not response.ok:
            raise RuntimeError(f"ComfyUI {route}: HTTP {response.status_code}: {response.text[:2500]}")
        return response

    def json(self, method, route, **kwargs):
        response = self.request(method, route, **kwargs)
        return response.json() if response.content else {}

    def preflight(self, classes):
        self.json("GET", "/system_stats")
        available = self.json("GET", "/object_info")
        missing = sorted(set(classes) - available.keys())
        if missing:
            raise RuntimeError("Missing ComfyUI nodes: " + ", ".join(missing) + ". Update/install the required ComfyUI version.")
        return available

    def upload(self, path):
        suffix = ".mp4" if Path(path).suffix.lower() == ".mp4" else ".png"
        name = "studio_" + digest(path) + suffix
        with Path(path).open("rb") as file:
            result = self.json("POST", "/upload/image", files={"image": (name, file, "video/mp4" if suffix == ".mp4" else "image/png")},
                               data={"type": "input", "overwrite": "true"})
        return "/".join(x for x in (result.get("subfolder", ""), result["name"]) if x)

    def idle(self):
        status = self.json("GET", "/queue")
        return not status.get("queue_running") and not status.get("queue_pending")

    def release(self):
        if not self.idle():
            return False  # A resumed stage may still be running; its saved prompt is awaited next.
        self.json("POST", "/free", json={"unload_models": True, "free_memory": True})
        return True  # ComfyUI processes this request in its worker; HTTP is not a completion acknowledgement.

    def release_after_job(self):
        """Do not lose a completed output if the idle-memory request fails."""
        try:
            return self.release()
        except Exception as exc:
            logging.warning("Memory release request failed; the next new job will retry it: %s", exc)
            return False

    def interrupt(self, prompt_id):
        self.json("POST", "/queue", json={"delete": [prompt_id]})
        self.json("POST", "/interrupt", json={})
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            if self.idle():
                return
            time.sleep(1)
        raise RuntimeError("ComfyUI did not stop the job. Restart ComfyUI before continuing.")

    def prune_design(self, project_name, stem, state):
        """Remove only this verified intermediate's local ComfyUI copies, while idle."""
        if not self.data_dir or urlsplit(self.url).hostname not in ("127.0.0.1", "localhost", "::1"):
            return False
        if stem not in ("design_1", "design_2") or Path(project_name).name != project_name:
            raise ValueError("Invalid intermediate path")
        checksum = state.get("sha256", "")
        if not re.fullmatch(r"[0-9a-f]{64}", checksum) or not self.idle():
            return False
        output_base = (self.data_dir / "comfy-output").resolve()
        folder = output_base / "studio" / project_name
        if not folder.resolve().is_relative_to(output_base):
            raise RuntimeError("Intermediate output path leaves the output directory")
        candidates = [(p, folder.resolve()) for p in folder.glob(stem + "_*.png")
                      if re.fullmatch(stem + r"_\d+_\.png", p.name)]
        input_base = (self.data_dir / "input").resolve()
        candidates.append((input_base / ("studio_" + checksum + ".png"), input_base))
        for path, parent in candidates:
            if not path.is_symlink() and path.is_file() and path.resolve().parent == parent and digest(path) == checksum:
                path.unlink()
        return True

    def execute(self, graph, destination, state_file, *, video=False, retry_failed=False):
        invocation_started = time.monotonic()
        destination, state_file = Path(destination), Path(state_file)
        fingerprint = hashlib.sha256(json.dumps(graph, sort_keys=True).encode()).hexdigest()
        state = json.loads(state_file.read_text()) if state_file.exists() else None
        if state and state.get("fingerprint") is not None and state["fingerprint"] != fingerprint:
            raise RuntimeError(f"Saved settings differ for {destination.name}. Start a new project.")
        if state and state.get("status") == "COMPLETED":
            if destination.is_file() and digest(destination) == state.get("sha256"):
                print(f"Using saved {destination.name}", flush=True)
                return destination
            # A known prompt may still have its original output; retrieve it, never resubmit.
        if state and state.get("status") in ("FAILED", "SUBMITTING"):
            if not retry_failed:
                raise RuntimeError(f"{destination.name}: previous stage failed or submission was interrupted. "
                                   "Use --retry-failed only when you want to run that stage again.")
            if not self.idle():
                raise RuntimeError("A GPU job is still running. Wait or stop it before retrying.")
            state = None
        if state is None:
            if not (self.release() if self.release_between_jobs else self.idle()):
                raise RuntimeError("ComfyUI has another job. This pipeline needs a dedicated idle service.")
            state = {"fingerprint": fingerprint, "status": "SUBMITTING", "created_at": time.time(),
                     "memory_release_requested_before_submit": self.release_between_jobs}
            if not self.release_between_jobs:
                try:
                    state['gpu_before'] = self.json('GET', '/system_stats').get('devices', [])
                except Exception:
                    state['gpu_before'] = 'unavailable'
            atomic_json(state_file, state)
            atomic_json(state_file.with_name(state_file.stem + "_workflow.json"), graph)
            result = self.json("POST", "/prompt", json={"prompt": graph, "client_id": destination.parent.name})
            if not result.get("prompt_id") or result.get("node_errors"):
                state.update(status="FAILED", error=str(result)[:2500])
                atomic_json(state_file, state)
                raise RuntimeError("Workflow validation failed: " + str(result)[:2500])
            state.update(status="RUNNING", prompt_id=result["prompt_id"])
            atomic_json(state_file, state)
        prompt_id = state.get("prompt_id")
        if not prompt_id:
            raise RuntimeError("Missing saved prompt ID; refusing automatic resubmission")
        try:
            metadata = self.wait(prompt_id, video)
            temporary = destination.with_suffix(destination.suffix + ".part")
            with self.request("GET", "/view", params={"filename": metadata["filename"],
                              "subfolder": metadata.get("subfolder", ""), "type": metadata.get("type", "output")}, stream=True) as response:
                with temporary.open("wb") as file:
                    for chunk in response.iter_content(1024 * 1024):
                        file.write(chunk)
            if not temporary.stat().st_size:
                raise RuntimeError("ComfyUI returned an empty output")
            if not video:
                with Image.open(temporary) as image:
                    image.verify()
            temporary.replace(destination)
            state.update(status="COMPLETED", sha256=digest(destination), output=metadata, completed_at=time.time(),
                         invocation_seconds=round(time.monotonic()-invocation_started, 3))
            if not self.release_between_jobs:
                try:
                    state['gpu_after'] = self.json('GET', '/system_stats').get('devices', [])
                except Exception:
                    state['gpu_after'] = 'unavailable'
                with (state_file.parent.parent / 'gpu_execution.jsonl').open('a') as stream:
                    stream.write(json.dumps({'stage': state_file.stem, 'seconds': state['invocation_seconds'],
                                             'gpu_before': state.get('gpu_before'), 'gpu_after': state['gpu_after']}) + '\n')
            atomic_json(state_file, state)
            if self.release_between_jobs:
                self.release_after_job()
            return destination
        except TimeoutError:
            self.interrupt(prompt_id)
            state.update(status="FAILED", error="Generation timed out")
            atomic_json(state_file, state)
            raise
        except KeyboardInterrupt:
            # Keep the known prompt ID: --resume can retrieve the same job.
            raise
        except Exception as exc:
            # Preserve the prompt ID for recovery. Failed inference is explicitly retryable;
            # transfer failures retain RUNNING so resume downloads the same output.
            if "execution failed" in str(exc) or "no longer exists" in str(exc):
                state.update(status="FAILED", error=str(exc)[:2500])
                atomic_json(state_file, state)
                self.release_after_job()
            raise

    def execute_pair(self, graph, destinations, state_file, *, retry_failed=False):
        """One submission, two downloads. Partial download recovery never resamples."""
        first, second = map(Path, destinations)
        first.parent.mkdir(parents=True,exist_ok=True)
        second.parent.mkdir(parents=True,exist_ok=True)
        self.execute(graph, first, state_file, retry_failed=retry_failed)
        state_file=Path(state_file)
        state=json.loads(state_file.read_text())
        saved=state.get('paired_outputs',[])
        if len(saved)==2 and all(path.is_file() and digest(path)==record['sha256'] for path,record in zip((first,second),saved)):
            return first,second
        metadata=self.wait(state['prompt_id'],False,output_index=1,expected_count=2)
        if metadata == state.get('output'):
            raise RuntimeError('Batch returned the same file twice; refusing to duplicate a design')
        temporary=second.with_suffix(second.suffix+'.part')
        with self.request('GET','/view',params={'filename':metadata['filename'],
                'subfolder':metadata.get('subfolder',''),'type':metadata.get('type','output')},stream=True) as response:
            with temporary.open('wb') as stream:
                for chunk in response.iter_content(1024*1024):stream.write(chunk)
        with Image.open(temporary) as image:image.verify()
        temporary.replace(second)
        state['paired_outputs']=[{'sha256':digest(first),'output':state['output']},
                                 {'sha256':digest(second),'output':metadata}]
        atomic_json(state_file,state)
        return first,second

    def wait(self, prompt_id, video, output_index=0, expected_count=None):
        deadline = time.monotonic() + self.timeout
        absent = 0
        while time.monotonic() < deadline:
            history = self.json("GET", f"/history/{prompt_id}").get(prompt_id)
            if history:
                absent = 0
                status = history.get("status", {})
                if status.get("status_str") == "error":
                    raise RuntimeError("ComfyUI execution failed: " + json.dumps(status.get("messages", []))[:2500])
                if status.get("completed"):
                    matches=[]
                    for output in history.get("outputs", {}).values():
                        values = output.get("gifs", []) + output.get("videos", []) if video else output.get("images", [])
                        matches.extend(value for value in values if value.get("filename", "").lower().endswith(".mp4" if video else ".png"))
                    if expected_count is not None and len(matches) != expected_count:
                        raise RuntimeError(f"Expected {expected_count} separate batch outputs, received {len(matches)}; refusing to duplicate an image")
                    if output_index < len(matches):
                        return matches[output_index]
                    raise RuntimeError("ComfyUI execution failed: no expected output file")
            else:
                queue = self.json("GET", "/queue")
                items = queue.get("queue_running", []) + queue.get("queue_pending", [])
                if any(len(item) > 1 and item[1] == prompt_id for item in items):
                    absent = 0
                else:
                    absent += 1
                    if absent >= 5:
                        raise RuntimeError("Saved ComfyUI job no longer exists after a service restart")
            time.sleep(2)
        raise TimeoutError("Generation exceeded STAGE_TIMEOUT")
