# V22 R4 — selected-reference integrity

Reconstructed from the supplied Revision 2 archive, the R3 Python patch, and the R3 Docker build files. The 2511 design/cleanup graph and prompts are unchanged. R4 retains the existing single 50-step Qwen 2.1 material pass; it does not retrain the model, add masks to Qwen, or introduce visual retry loops.

## What changed
- A selected primary SKU with a valid reference is not removed merely because the vision recognizer reports absent, uncertain or failed. This supersedes the old `STUDIO_V22_ABSENT_MATERIAL_POLICY=skip` setting.
- Conditional fallback uses only existing visually matching surfaces; it does not invent new cladding. ACP substrate cannot be proven from a rendered photo. Selected material presence in final pixels is still unverified.
- Missing valid references for selected primary families cause an explicit input error instead of an incomplete model run. One primary SKU per family remains the supported design. Unassigned duplicate/secondary rows are recorded.
- Each option writes an input manifest and graph under `material_attempts/option_<n>_<id>/` before inference. `material_inputs_<n>.json` records actual graph-linked references (file hashes, dimensions, image tokens, product IDs, recognition status), selected products, and unverified conditioning status. Raw generated public-framing image remains `raw_material_option_<n>.png`.
- Startup logs show active catalog counts, including a warning for missing families. The provided ZIP contains catalog metadata only (24 wood entries, 34 ACP entries, zero marble entries), not the swatch image files. Runtime/build Google Drive provisioning must succeed or actual catalog images must be supplied separately. This release cannot fabricate missing manufacturer products.
- Benchmark supports individual and combined product-family cases with a fixed seed and frozen placement plan.

## Deploy
In PowerShell, extract this ZIP, enter `refactored-chainsaw-main`, and run:

```powershell
docker build --platform linux/amd64 -t neuraapp/elevation-studio:v22-r4 .
docker push neuraapp/elevation-studio:v22-r4
```
Change the existing RunPod endpoint image tag to `neuraapp/elevation-studio:v22-r4`. Retain your existing network volume and credentials. For the existing browser UI retain Load Balancing and SERVERLESS_MODE=http; for an API-only queue endpoint retain queue mode. The Dockerfile, entrypoint, and VERSION are included. No separate R3 patch is needed.

Recommended initial material test variables (keep the rest of your existing endpoint configuration):

```env
STUDIO_GENERATION_MODE=v22
QWEN2511_DESIGN_STEPS=70
QWEN21_MATERIAL_STEPS=50
STUDIO_V22_MATERIAL_CFG=3.0
STUDIO_MATERIAL_REF_MAX_DIM=768
STUDIO_UNSELECTED_MATERIAL_ACTION=preserve
STUDIO_V22_VISION_GROUNDING=1
STUDIO_V22_USE_SOURCE_LATENT=0
STUDIO_V22_SHIFT_MODE=fixed
STUDIO_V22_KV_CACHE_DEVICE=off
STUDIO_V22_ENFORCE_PROTECTED=1
```
Remove the old ABSENT_MATERIAL_POLICY=skip setting (R4 ignores it). Regenerate materials on an existing project rather than simply resuming completed R3 outputs. Re-select materials if the project did not originally have all intended SKUs.

## Diagnostic benchmark on a Linux GPU Pod with ComfyUI running

```bash
PROJECT=/runpod-volume/elevation-data/projects/YOUR_PROJECT_ID
.venv/bin/python scripts/material_benchmark.py "$PROJECT" --option 1 --dims 768 --cfgs 3.0 --families wood acp marble all --seed 777 --steps 50
```
Use `/workspace/elevation-data/projects/...` if your Pod volume is mounted there. Requires all three valid selected products and original source swatches. Cases fail clearly if an intended family is not selected. All results are saved under the project benchmarks directory, without replacing the production image. For a raw-vs-restored production comparison inspect `raw_material_option_1.png` and `option_1.png`.

## Validation and limits
35 targeted tests passed using simulated GPU transport and synthetic image fixtures. No real Qwen GPU inference, Docker build or RunPod warmup was performed here. The upstream ComfyUI repositories remain unpinned as in the R3 Dockerfile. CFG 3 and 768px are a test baseline, not proven optimal values. Retaining inputs fixes a software-level cause of missing products, but cannot guarantee that the transformer reproduces every material. Existing protected-box restoration may still obscure desired cladding or cause seams. The included historical validation files describe earlier releases, not new R4 GPU results.
