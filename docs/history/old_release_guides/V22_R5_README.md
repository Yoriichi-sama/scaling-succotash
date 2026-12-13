> Historical R5 instructions. R6 users should follow START_HERE_R6.txt instead.

# V22 R5 — Six material combinations in one browser job

This is the complete R4 repository with a new independent diagnostic workflow. All normal generation code, Qwen 2511 prompts/graphs, Qwen 2.1 graph builder, existing production regeneration and Dockerfile are retained. It is not six different model checkpoints.

## Deploy

Extract the ZIP, enter `refactored-chainsaw-main`, and build/push:

```powershell
docker build --platform linux/amd64 -t neuraapp/elevation-studio:v22-r5 .
docker push neuraapp/elevation-studio:v22-r5
```

Update the existing RunPod container image to `neuraapp/elevation-studio:v22-r5`. Keep the network volume, credentials and model settings from R4. For the existing browser UI use Load Balancing, `SERVERLESS_MODE=http`, port 8765, and one active/max worker for testing. One active worker incurs ongoing GPU charges. This avoids a scale-to-zero risk while the browser worker is running background generation. No new environment variables are required. The browser API is an internal studio route, not a new RunPod queue API action.

## Browser workflow

1. Open a V22 project with at least one verified, saved 2511 design.
2. The comparison uses the **saved** product selection for the chosen design. Make sure one primary wood, ACP, and marble SKU with a real original catalog swatch is saved for it. If not, use the existing material regeneration form to select those products first (that existing operation also generates a production material result).
3. In the `Compare six material combinations` panel, select Design 1 or 2, leave seed 777 (or enter another fixed seed), and click `Run all 6 material tests` once.
4. The worker executes the six cases sequentially on one GPU, under the same global GPU lock as normal jobs. The panel polls the project and displays candidates as they complete, beside the original baseline. Download each image or the complete diagnostic ZIP after all six finish.

| Case | Product references supplied to Qwen |
|---|---|
| Wood only | Wood |
| ACP only | ACP |
| Marble only | Marble |
| Wood + ACP | Wood, ACP |
| Wood + Marble | Wood, Marble |
| All three | Wood, ACP, Marble |

This deliberately follows the requested six-case matrix; ACP + Marble without wood is not included. Each candidate starts independently from the same frozen 2511 canvas, not the preceding candidate. The same three swatches are normalized once; the vision placement plan is resolved once. The seed, 50-step default, CFG 3 default, 768px default, BF16, native Euler/simple, native noise initialization, and reference order wood/ACP/marble are fixed within a batch. Steps, CFG, maximum reference dimension and crop mode use the deployment's existing settings at start; the batch always uses native fixed shift, cache off, full denoise, preserve-unselected, and no protected-box compositing. This intentionally measures raw model behavior, not the production composited image. There is no visual reject/delete or automatic retry, video, new 2511 design or material report generation in the comparison job. Normal production output files and project configuration remain unchanged.

Outputs are retained in `projects/<PROJECT_ID>/material_comparisons/<RUN_ID>/` on the existing data volume. The latest run appears in the UI. Older runs remain on disk; a technical failure stops further submissions and retains the completed images. Start a fresh batch after correcting a failure; interrupted batches are not automatically resumed. The downloaded comparison ZIP includes the original baseline, padded baseline, all six candidate images, raw model images, normalized reference swatches, per-case prompt/workflow/input manifests and a summary. A completed batch requires six inference calls and incurs their GPU compute charges.

## CLI on a GPU Pod

With ComfyUI already running and no other GPU job active:

```bash
PROJECT=/workspace/elevation-data/projects/YOUR_PROJECT_ID
.venv/bin/python scripts/material_six_batch.py "$PROJECT" --option 1 --seed 777
```

Use `/runpod-volume/elevation-data/projects/...` for the Serverless volume location. The CLI acquires the global GPU lock itself; do not invoke it from a second concurrent GPU job.

## Limits and validation

The supplied R4 ZIP contains catalog metadata (24 wood, 34 ACP, zero marble entries), not manufacturer swatches. The existing Google Drive provisioning or actual product catalog must supply all three selected images. Missing/invalid materials fail before any Qwen generation. The comparison is diagnostic: exact SKU fidelity and region preservation are not guaranteed. Pixel-difference diagnostics are not material verification.

39 targeted tests pass (35 existing + 4 new), covering six independent graph submissions, frozen reference subsets and seed, absence recognition retaining references, unchanged production files, missing-material preflight, partial failures and authenticated browser API/file access. Python compile and JavaScript syntax checks pass. No actual GPU inference, Docker build, RunPod startup or visual browser rendering was tested. Historical validation documents refer to prior versions. The upstream ComfyUI dependencies remain unpinned in the inherited Dockerfile.
