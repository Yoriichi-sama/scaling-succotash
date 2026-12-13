# ALEX Elevation Studio V22 R13 | RunPod startup audit

**Decision — test on one worker.** The R12 source had startup and idle traffic problems. A Failed metric with an empty log does not establish which layer failed. I could not verify the deployed tag, endpoint settings, worker events or charges. This archive contains source and build scripts. No image has been published and no endpoint has been changed.

## 1. Limit usage and isolate the failure

Close old Studio tabs, turn off external monitors during diagnosis and check **Active workers = 0**. Set **Max workers = 1** for this test. Check the time range of Metrics and Billing separately. A browser visit can start a worker before a generation is submitted. Zero active workers allows scale-down. It does not prevent incoming traffic from starting a worker.

Open the endpoint's **Workers** view and look for an allocated worker, its state and the image revision around the failure time. Check deployment and system events as well as application logs. Record the UTC time, worker ID if any, image digest, status and HTTP code. Keep API keys, registry passwords, private token URLs and customer images out of screenshots.

| Last evidence | Next check |
|---|---|
| No worker appears | Check endpoint state, available GPUs in the volume's location, account limits and whether the request reached this endpoint. A 401/403 warrants an authentication check. |
| Worker appears but no ALEX line | Check registry access, exact repository and tag, Linux AMD64 manifest, image pull, disk, volume mount, command override and log filters. Test the small probe below. |
| Entry message, no Python message | Check the mounted data path, permissions, virtual environment and entrypoint errors. |
| Python starts, no HTTP ready line | Check imports, address binding, configured ports and project directory permissions. |
| HTTP ready, worker never healthy | Align the exposed HTTP port, PORT and PORT_HEALTH. Check /ping on the health port. |
| Probe works, Studio fails | Compare the full image's pull, size, startup messages, dependencies and mounted data. The probe has no model or CUDA dependency. |
| Studio opens, first generation fails | Check the project error and worker logs for the product catalogue, checkpoint access, GPU, ComfyUI nodes and available storage. |

## 2. Build the diagnostic image first

Use Windows PowerShell in the extracted folder containing Dockerfile. Start Docker Desktop in Linux container mode. Substitute your own private registry repository for the example below. Choose a new tag if this one already exists.

```powershell
$repo = 'neuraapp/elevation-studio'
.\scripts\build_runpod.ps1 -Repository $repo -Probe
```

The script builds for linux/amd64, inspects the local architecture, starts the real entrypoint with external networking disabled, checks HTTP, then removes only its test container. It publishes only with the explicit -Push switch. To publish the diagnostic image after registry login, run the following command.

```powershell
.\scripts\build_runpod.ps1 -Repository $repo -Probe -Push
```

Use the resulting **v22-r13-probe** tag in a separate temporary Load Balancing test endpoint or a controlled test revision. Keep a record of your previous image and settings for rollback. A live probe can incur worker charges. Match the intended GPU, region, port and volume constraints first. If scheduling fails, compare a test endpoint without the volume. Leave the original volume intact.

## 3. Configure Load Balancing

| Field | Value for the existing custom port |
|---|---|
| Endpoint type | Load Balancing for the browser UI |
| Expose HTTP Ports | 8765 |
| Container command and entrypoint overrides | Clear both and use the image defaults |
| Health check endpoint | /ping |
| Active / maximum workers | 0 / 1 during diagnosis |
| Idle timeout | Start with 30 seconds for interactive testing. Higher values extend billed idle time. |
| GPU and storage | Use the existing A100 80 GB configuration if available in the volume location. Keep the existing data path. |
| Access | Preserve authentication. Attach registry credentials for private images. |

Set these environment variables in the endpoint configuration.

```dotenv
SERVERLESS_MODE=http
PORT=8765
PORT_HEALTH=8765
HEALTH_CHECK_PATH=/ping
COMFYUI_HIGHVRAM=0
```

Leave STUDIO_BIND unset so the container listens on all interfaces. The R13 images default to port 80 when no port override is supplied. The example above explicitly uses 8765 for both ports. Port 8188 is internal to ComfyUI. The image uses /runpod-volume/elevation-data if the volume is mounted there, otherwise /workspace/elevation-data. Preserve DATA_DIR if yours differs. Ephemeral storage can lose projects and force repeat downloads.

For a private endpoint, use a locally configured RUNPOD_API_KEY environment variable. Make one request and allow time for a cold start. This check can start a billed worker.

```powershell
$base = 'https://YOUR_ENDPOINT_ID.api.runpod.ai'
$headers = @{Authorization = "Bearer $env:RUNPOD_API_KEY"}
Invoke-RestMethod -Uri "$base/ping" -Headers $headers -TimeoutSec 150
```

Expect **alex-probe-r13** and **ready**. If the probe also gives no startup line, save the worker event and timestamp for RunPod support. Further prompt or sampler changes cannot diagnose this stage.

## 4. Test the full image

Use a private repository because the build can include company textures. Run the same checks on the full image. The build downloads CUDA dependencies and ComfyUI, and tries the configured product archive. Model weights are separate.

```powershell
.\scripts\build_runpod.ps1 -Repository $repo
# Publish only after successful local checks and registry login
.\scripts\build_runpod.ps1 -Repository $repo -Push
```

Select the published **v22-r13** tag and confirm its digest. Replace the probe image, keeping the same HTTP settings. Check for these messages in order.

1. [ALEX] Container entrypoint started
2. [ALEX] Python entrypoint running
3. [ALEX] HTTP boot
4. [ALEX] HTTP ready. Engine idle.

Repeat the single /ping request. Expect HTTP 200 and service **studio**. Then check **/api/health** through your authenticated access route. If STUDIO_TOKEN is set, use **/<token>/** for Studio and **/<token>/api/health** for engine status. The infrastructure check stays at **/ping**. Keep the private access route or authenticated reverse proxy for browser use. Never embed a RunPod API key in browser JavaScript.

An idle engine before the first job is expected. A successful /ping confirms the web process can accept requests. Submit one small building photo using a finish available in the catalogue. Check the engine messages, both options and the downloaded images.zip. The first job can download large weights. Check models.json against the persistent cache and ensure sufficient space and authorized access. The ZIP contains catalogue metadata and examples. Actual swatches must be installed in the image or fetched from the configured Drive source. If the catalogue is incomplete, supply the missing family.

Keep the Studio tab connected while generating. HTTP jobs run in a background thread and a worker can scale down after polling stops. A refresh or browser suspension can interrupt a long job. Check saved project status before resubmitting. Use **SERVERLESS_MODE=queue** on a separate queue-based endpoint for unattended SDK jobs, with sufficient execution timeout and persistent storage. Queue mode has no Studio web UI. A queue health action returns engine **not_probed**. To roll back, restore the previous image digest and settings.

## 5. Adversarial retest

- R12 failed four checks for eager engine work on HTTP startup, queue health, missing input and a missing saved project. R13 passes all four. Health, boot and catalogue inspection do not start ComfyUI. Queue and browser listeners are separate.
- The original idle page requested project state every three seconds. R13 requests status during an active job. A second test reproduced 100 consecutive retries after loss of the worker. R13 stops after three failed refreshes and suggests reloading.
- Windows briefly blocked two status updates during a broad run. R13 retries transient replacement errors and clears the busy flag even if writing the status fails. The two affected browser tests and ten startup tests passed together.
- Local HTTP checks launched both Python entrypoints on separate app and health ports. A browser API submission completed five simulated workflow graphs and produced images.zip. JavaScript checks used a simulated browser environment. The PowerShell script was checked against a simulated Docker CLI, including a blocked push on failure.
- Configured image-only suite — 139 passed. Full repository — 259 passed, 26 additional subtests passed, 57 failed. The 57 failure IDs match R12 exactly. They include older pipeline, estimates, scale, web and video tests. See docs/R12_EXISTING_FAILURES.txt for the list. The full repository remains red.
- **Still unverified** — Linux Docker build, registry pull, deployed worker scheduling, volume access, remote downloads, actual GPU execution, image quality and live costs. Docker Desktop was unavailable locally. The ComfyUI build follows upstream unless a tested COMFYUI_COMMIT is supplied. No claim of production readiness.

To reproduce CPU checks from the project root with the dependencies installed, run the following commands.

```powershell
python scripts/check_runpod.py
python -m pytest -q
python -m pytest -q tests --continue-on-collection-errors
node tests/test_idle_polling.js
node tests/test_material_selector.js
```

RunPod references include [health checks and port configuration](https://docs.runpod.io/serverless/load-balancing/overview), [endpoint settings](https://docs.runpod.io/serverless/endpoints/endpoint-configurations) and [billing](https://docs.runpod.io/serverless/pricing).
