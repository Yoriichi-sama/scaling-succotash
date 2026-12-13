# ALEX Elevation Studio V22 R17 | Finished design to video

Release candidate for the HTTP browser app on a single temporary worker. This integrates the supplied Wan R8 workflow. Download your existing images and ZIPs **before** rebuilding or replacing a temporary worker. Keep the original building photos separately.

## Upgrade an R16 GitHub deployment

1. Use the update ZIP on a copy of the original R16 repository, or use the full ZIP for a clean checkout. Extract into the repository root where Dockerfile, studio, scripts, web and wan sit together. Keep your own product images, catalogue and WebP previews. Review local changes before merging. Never commit credentials or model weights.
2. Use the root Dockerfile with the existing Load Balancing HTTP setup. The image includes FFmpeg and three ComfyUI extensions for Wan. The default build follows the supplied repositories. For repeatable builds set COMFYUI_COMMIT, WAN_REF, KJ_REF and VHS_REF to revisions that you validate together. Build revisions are recorded under COMFYUI_DIR.
3. Keep the existing R16 environment or copy RUNPOD_TEMP.env.example. For a temporary container use DATA_DIR=/workspace/elevation-data and STUDIO_REQUIRE_VOLUME=0. Use HTTP port 8765, the matching health port and /ping as in the example. Keep one worker for this test. Keep the session alive through the image and video run. Worker loss can remove every model, project and video. The image ZIP is a download, not a restore point.
4. DOWNLOAD_MODELS=1 enables image setup on first use. DOWNLOAD_WAN_MODELS=1 enables an additional seven checkpoints only on the first requested video or when missing. Set it to 0 only with the Wan files already installed. ATTENTION_MODE=sdpa is the supplied video default. MODEL_DOWNLOAD_TIMEOUT=3600 and STAGE_TIMEOUT=7200 are application settings. They do not reserve a worker or extend platform limits. Leave COMFYUI_HIGHVRAM=0 for handoff. Budget disk for both model sets, cache, application and outputs. Use your 80 GB A100 class worker for the first benchmark if available. Capacity and time remain unmeasured on that hardware.
5. Check the worker log for 2026.12.13.v22-r17-github. On your PC run the **updated** launcher in PowerShell.

~~~powershell
python studio_local.py YOUR_ENDPOINT_ID
~~~

Use the endpoint ID alone. Enter the RunPod API key at the hidden prompt. If you configured a separate STUDIO_TOKEN, keep the same URL-safe secret on the worker and in the launcher's local environment. Otherwise omit it on both. No new video key is required. Keep a previously exposed token out of use. Never paste either credential into the browser address bar.

## Make one video

1. Choose a building photo, style, Wood, Solid Colour and Marble as desired. Auto, exact products and None are available. WebP previews belong under products/webp/wood, products/webp/solid and products/webp/marble. Keep the original textures in their product folders. A second preview may use the product name plus -2.webp unless another product owns that name.
2. Create the pair. Qwen Edit 2511 still handles cleanup and architecture before Qwen 2.1 applies the finishes automatically. There is no tracing step. The video buttons appear only after both material images are available.
3. Under **With your materials**, compare each candidate against its base. Check the upper façade, openings, light strips, shade and product coverage. A material warning stays visible. If a sheet is missing, reapply materials or generate a fresh pair before requesting a video.
4. Click **Generate video from Design 1** or **Generate video from Design 2** once. Each button selects that complete finished façade. Previews, raw designs, comparison-only edits and separately downloaded alignment corrections are excluded. A second video requires a separate click on the other result.
5. Wait for the two arc checks and final encoding. Play the result, then use **Download video · MP4**. Download the image ZIP separately. Save both locally before the temporary worker is released. There is no automatic video submission on refresh.

## What the video does

The selected PNG is verified against both saved aliases and its request record, copied, then fitted to a multiple-of-32 canvas without cropping. Both axes must be at least 128 px with aspect ratio from 1:4 to 4:1. The pixel budget is 832 × 480. Output varies by aspect ratio.

Wan 2.2 I2V A14B uses high and low FP8 weights, two Lightning LoRAs, CLIP Vision, UMT5 and the Wan VAE. Each outward move uses 65 frames at 16 fps with 8 steps split 4+4. The camera brief preserves the source lighting. FFmpeg interpolates the two arcs and reverses them for the return moves. The silent MP4 contains 381 frames at 24 fps, or 15.875 seconds. This is a synthetic view. Never infer construction geometry or sheet quantities from it.

## Recovery and cost

- Two outward generations are normal. Motion screening can allow a second attempt on each side. A recognised out-of-memory failure may retry with 4 and then 8 swapped blocks. An explicit retry can incur more GPU work. A download or screen failure leaves the PNGs and image ZIP intact.
- For a video failure read the first worker error, then choose **Retry video**. Accepted branches can be reused. A duplicate click for a verified completed video returns the existing file. A changed material image gets its own identity. Old files remain on disk until the workspace is removed.
- If startup reports missing nodes, check the Docker build and extension revisions. If the model list is empty, verify the paths under DATA_DIR/models and the two separate manifests. Do not point the worker to an unattached volume. If setup rejects a truncated file, replace that specific checkpoint. The quick file check cannot certify provenance.
- The browser app uses the local launcher's authenticated HTTP route. The older queue handler and image CLI have no new video operation. For a separate manual Linux Pod installation run setup.sh, then .venv/bin/python scripts/download_models.py --wan before video. The Serverless HTTP app handles this on demand.

## Verification

Run these from the source root with Python dependencies, pytest, Node, FFmpeg and ffprobe installed.

~~~text
python scripts/check_wan.py
python scripts/check_runpod.py
python -m pytest -q
node tests/test_video.js
~~~

On a worker with a running local ComfyUI and all weights already present, python scripts/check_wan.py --engine checks advertised nodes and choices without generating. For the first real render keep both PNGs, the MP4, the worker revision and the per-video state/video_processing.json. Compare the first, both extreme and closing frames with the final PNG. Reject missing panels, invented sides, moving windows and changing time of day. Validate on different aspect ratios, night scenes and building types before client use.
