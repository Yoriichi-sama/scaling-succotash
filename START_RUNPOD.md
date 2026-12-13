# ALEX V22 R17 | Temporary worker setup

Read [the R17 guide](R17_GUIDE.md) for the optional Wan video stage and current upgrade instructions.

**Download your current images before redeploying.** A replacement worker may start empty.

## 1. Check the existing project first

If the original worker is still accessible, avoid stopping it or changing the volume until you have checked for saved projects. Run the launcher from the extracted folder using Python 3.10 or newer on your own computer. This step also works with the original R13 HTTP browser app. Opening the page can wake a billed worker.

```powershell
python studio_local.py YOUR_ENDPOINT_ID
```

Replace YOUR_ENDPOINT_ID with just the ID before .api.runpod.ai. Run in an interactive PowerShell window. Type a valid, appropriately scoped Runpod API key at the hidden prompt on your own computer. An existing local RUNPOD_API_KEY environment variable is also supported. Never put the key in GitHub, browser JavaScript, the URL or a chat message. If you set a separate STUDIO_TOKEN on the worker, the local launcher also needs that value in the local STUDIO_TOKEN environment variable.

Use the private loopback link that opens. Keep the terminal open. The launcher forwards requests to the specified endpoint over HTTPS and supplies authorization on the server side. It prefers the worker that handled the previous response when Runpod supplies a worker ID. It does not keep a worker alive on its own or automatically replay an upload. The address is temporary and must stay private. Ctrl+C stops the launcher. For a shared website use an authenticated server-side proxy with per-user access controls instead of exposing this local helper.

Check the project list before submitting. If your project is there, download available results or resume the interrupted work only when ready to pay for remaining stages. A lost ComfyUI prompt can require a second explicit retry after the first check confirms the old prompt is gone. If you see 401, verify your local key, endpoint permissions and account. If the list succeeds but an old project is absent, check the original volume and directory. Changing DATA_DIR will not copy or recover old files. An overwritten or discarded container filesystem may be unrecoverable.

## 2. Update from GitHub

Keep your working endpoint settings. Merge the extracted files at the root of your existing GitHub repository. Keep any custom catalogue entries and textures. Use the main Dockerfile, Load Balancing mode and HTTP port 8765. Keep authentication enabled. See RUNPOD_GITHUB.md for troubleshooting.

For the current temporary setup use the following values. RUNPOD_TEMP.env.example gives the full example. You can leave existing model, catalogue and authenticated launcher settings as they are.

~~~dotenv
SERVERLESS_MODE=http
PORT=8765
PORT_HEALTH=8765
HEALTH_CHECK_PATH=/ping
DATA_DIR=/workspace/elevation-data
STUDIO_REQUIRE_VOLUME=0
~~~

No volume is required. Use a maximum of one worker for this temporary workflow. A new worker may have to download the model files and textures again. Keep the page open during generation. Save both the original results and any corrected PNG to your computer immediately. An optional aligned copy is separate from the project ZIP.

## 3. Confirm the new build

Check the version in the startup log or the private api/health response. Expect 2026.12.13.v22-r17-github and storage_blocked false. Open Studio again through your usual local launcher. Make a new pair with the same photo, same available materials and a fixed seed. See R17_GUIDE.md for the automatic workflow.
