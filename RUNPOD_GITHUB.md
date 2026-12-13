# ALEX V22 R17 | GitHub deployment

Read [the R17 guide](R17_GUIDE.md) for the optional Wan video stage and current upgrade instructions.

**Read [START_RUNPOD.md](START_RUNPOD.md) first for authentication, project recovery and temporary storage.**

This is the full development source for the Load Balancing browser app. It includes the application and both Dockerfiles. Keep your existing tests, project data, original catalogue, examples and repository history. Check the diff before merging into an existing repository, especially any existing ignore rules and catalogue entries. Keep the repository private. Do not commit API keys, .env files, model weights or customer data.

## R13.2 creation errors

Update the worker and browser files together. Use the launcher on your own computer.

The earlier generic message came from a non-success HTTP status and a JSON body missing a usable error field. A missing material normally produces a specific validation message. The screenshot alone cannot identify the live HTTP response.

- **Worker check failed** means the browser could not confirm the catalogue. Only the read-only check can retry once after a quick network failure or HTTP 502, 503 or 504. The photo has not been sent.
- **No textures available** means one or more selected families have no catalogue files. Inspect the private Studio api/schema response under catalog. For Marble + Wood, confirm both marble and wood have entries. Supply the actual texture files under products/marble and products/wood, or install your authorized catalogue. A reference in catalog.json alone is insufficient. With an empty catalogue and automatic download available, the first creation can still install the textures. With a partial catalogue, Studio does not overwrite existing assets.
- **Create failed** means the upload was attempted. Record the HTTP status and short request ID if shown. Search the worker log for the same ID. A gateway response may have no matching application ID. Check saved projects before another attempt. The app never retries the creation POST automatically.
- If you still see the old message, check the active release and reload the page. In Chrome DevTools, open Network and inspect the projects entry under Response. Share only the status and sanitized error text. Do not copy the authorization headers, private URL, photo payload or full HAR file.

**Local evidence.** 147 configured Python tests passed. The browser submission function ran against a real local HTTP listener with a simulated image backend. With Marble + Wood and seed -1 the test created a project, exercised five mock graphs and produced images.zip. With the marble fixtures removed it made only a catalogue request. A simulated 503 with a message field reproduced the old generic warning. Run node scripts/check_submit.js to repeat the browser error and retry tests without a GPU. The earlier 57 failures outside the configured suite were not re-evaluated for this patch.

## Find the failed stage first

In Runpod, open Serverless, choose the endpoint and open **Builds**. Match the latest build to the branch and commit you intended. Check the active revision separately. Record the first build error, not just the final exit code. Worker logs can be empty if a build failed before the worker started.

| Evidence | Next action |
|---|---|
| No build for the expected commit | Check repository authorization, selected branch and GitHub release. For an existing integration, Runpod documents a published GitHub release as the update trigger. A push alone can leave the old deployment active. |
| Cannot find requirements.txt, VERSION or scripts | Confirm the contents of this archive are at the repository root on the selected commit. Check exact filename case. |
| Build 1/4 fails | Check CUDA wheel fetches, Python installation and the first pip error. |
| Build 2/4 fails | Check the ComfyUI clone and the dependency resolver output. The upstream commit can change between clean builds. |
| Build 3/4 fails | Check the first import or HTTP test error. The test runs inside the build without model downloads, using local ports. |
| Build 4/4 appears but the build fails | Check the final release stage in Builds, including upload and testing. The last Dockerfile line alone does not prove deployment. |
| Build completed, no worker assigned | Check the active release, account limits, GPU capacity and network volume location. Look under Workers for platform events. |
| Worker running but not ready | Confirm HTTP and health ports match, health path is /ping and the image entrypoint is used. For an authenticated endpoint, send the required credentials through your normal authenticated client. |
| /ping returns Studio but generation fails | Check the project error, catalogue, GPU access, available storage, all six files in models.json and the ComfyUI logs. |

The Runpod GitHub builder currently limits the Docker build step to 30 minutes and the final image to 80 GB. The build uses public CUDA, fetches PyTorch and ComfyUI, and excludes checkpoint baking. A fresh build still needs sufficient download bandwidth. Layer reuse depends on the builder. The product archive download has a two-minute limit during the build. With no available products, a project request can retry the download. If the catalogue is incomplete, check the actual texture files for each family.

## Deploy from GitHub

1. Extract the ZIP locally and put the files from inside it into the repository root. The root should directly contain Dockerfile, Dockerfile.probe, requirements.txt, VERSION, docker_entrypoint.sh, serverless_handler.py, scripts, studio, custom_nodes, web and products. Avoid an extra folder or a committed ZIP. Merge .gitignore and .gitattributes with existing rules if present.
2. Commit to your intended branch. For a new endpoint, use Import Git Repository, select the repo and branch, then enter **Dockerfile** as the Dockerfile path. For an existing GitHub deployment, verify the configuration, then publish a new GitHub release targeting the intended commit when ready to deploy. Check the corresponding build in Runpod. Deployment may incur charges.
3. Use Load Balancing for the browser, expose HTTP 8765 and leave command and entrypoint overrides empty. Preserve your authenticated access. The following example uses temporary container storage. For initial diagnosis use Active workers 0 and Max workers 1. Do not change a shared live endpoint without accounting for existing jobs.
4. Add the environment variables below. Never expose the internal ComfyUI port. The image defaults to HTTP on port 80 unless overridden.

```dotenv
SERVERLESS_MODE=http
PORT=8765
PORT_HEALTH=8765
HEALTH_CHECK_PATH=/ping
DATA_DIR=/workspace/elevation-data
STUDIO_REQUIRE_VOLUME=0
COMFYUI_HIGHVRAM=0
```

5. After the correct build is active, request /ping once using your authenticated route. Look for service **studio** and version **2026.12.13.v22-r17-github**. Use the local launcher with the same optional STUDIO_TOKEN. It handles the private path and RunPod authorization. The public infrastructure health route stays at /ping. Keep authentication enabled. A request can start a paid worker.
6. Check /api/health through your private route. An idle engine before a job is expected. Use one sample project with a known available material. Keep the Studio tab connected while generating, since a worker can scale down during a detached background job. Verify the two output images on a real GPU before scaling up.

## Optional isolation test

If the full build or launch fails, use a separate temporary Load Balancing test endpoint pointing at the same GitHub commit. Enter **Dockerfile.probe** for its Dockerfile path. Leave the main endpoint on **Dockerfile**. The small test returns service **alex-probe-r13-github** at /ping. It only checks the HTTP route and basic worker launch. A remote probe can still incur charges. No local Docker push, registry login or GitHub Action is needed for this workflow.

## Verification scope

See [the R17 audit](R17_AUDIT.md) for local checks and remaining limitations.
