# Material choices and camera arcs

## Material selector

Each wood, ACP and marble selector now starts at **Auto**. The same choices work
when generating new designs and when regenerating materials on saved designs.

| Choice | Behavior |
| --- | --- |
| Auto (default) | Choose a random available SKU in this category. Saved project seed/revision makes retries reproducible. |
| A specific SKU | Use this exact SKU and its matching image. |
| None | Omit this cladding category and request paint/plaster on those areas. |

All None is valid: Qwen receives only the saved design and a paint/plaster brief.
It receives no product images, and the quotation contains no invented SKU rows.
An unchanged paint-only output is marked for visual review, rather than rejected
for failing to apply a SKU. Auto in an empty category applies no product from it.

API examples:

```json
{"selected_skus":{"primary_wood":"auto","primary_acp":"YOUR_ACP_SKU","marble":null}}
```

Omitted keys mean Auto. Explicit `null` or `"none"` means None. `{}` means Auto
for all categories. Exact SKU choices are retained when refreshing designs.
Changing a SKU also changes the product image: the old positional reference-file
cache could otherwise keep the previous material's image.

## Camera movement

The previous prompt prohibited orbit/circular movement and kept the lens facing
the facade at a fixed plane distance. The postprocessor only reversed that one
clip, so it could not produce two different outward directions.

The updated profile generates TWO WAN clips from the same selected final image:

1. Starting view to a shallow left arc with a gentle rise.
2. Starting view to a shallow right arc with a gentle rise.

The final video plays **start -> left -> start -> right -> start**, using actual
frame reversal for each return. Each leg lasts approximately 7 seconds. Delivery
is **1677 frames / 60 FPS = 27.95 seconds**, H.264 / YUV420p, without audio.
Files: `showcase_left.mp4`, `showcase_right.mp4`, `showcase_combined.mp4`, and
`showcase.mp4` (combined alias). `showcase_forward.mp4` is a legacy alias for the
left outward source. Raw outward clips retain WAN's original 16 FPS timing.

The existing WAN model, LoRAs, 832x480 canvas, 129 frames and 8-step (4+4) schedule
are retained. Two outward clips cost roughly twice the inference of one clip.
A failed motion screen permits up to two attempts per direction per invocation;
explicit Resume / retry permits new attempts while keeping an accepted direction.

Motion screening uses tracked central-image features distributed across the
frame. It rejects insufficient coherent movement even if trees or lighting move.
It is NOT semantic facade segmentation or a calibrated camera trajectory check:
it cannot prove the requested orbit angle, direction, 3D parallax, or unchanged
architecture. Inspect balcony edges, columns and recesses in a real Pod output.
The renderer does not add a fake 2D pan/zoom to a static source.

Successful direction clips and their QC reports are cached under `video_arcs/`.
Old diagonal-video checkpoints cannot substitute for the new arc generation.
Existing completed projects show **Generate corrected arc video**. Previous video
files are archived in `previous_videos/` before a replacement is generated.

## Install on the Pod

Extract this complete repository into a new folder, keeping your existing models,
data directory and project outputs. Activate the same Python environment used to
run the app, then install the updated requirements (OpenCV is needed for motion checks):

```bash
python -m pip install -r requirements.txt
bash web.sh
```

If your existing deployment uses the serverless Dockerfile, rebuild that image
from this repository and retain the existing volume/environment settings.
Refresh the web page after restarting to load the updated selector JavaScript.

## Container startup repairs

The video-processing module had an incomplete beginning that caused an import
error. Its helpers are restored, and the Docker build now compiles the Python
sources before installing the large model dependencies. Shell entrypoints are
normalized to LF line endings. Dependency installation uses the requirements
file rather than unquoted `>=` arguments that the shell treats as redirection.
FFmpeg commands detect support for `-fps_mode`, falling back to `-vsync` on older
builds such as Ubuntu 22.04's FFmpeg.

Runtime product downloads now run during background warmup after the HTTP
listener starts. Startup failures print their exit code; ComfyUI startup failures
also print the last 30 engine-log lines. `/ping` remains in its initializing state
until the engine is ready.

Rebuild and deploy a **new image tag** from the extracted repository. Merely
uploading these files to GitHub will not update an existing container image.
Set `SERVERLESS_MODE=queue` when using this app's queued `/run` or `/runsync`
handler, or `SERVERLESS_MODE=http` for its web/load-balancing mode. Set the exposed
HTTP port and `PORT` consistently (this Dockerfile defaults to 8765); `PORT_HEALTH`
must match the health listener's port. Set `DATA_DIR` explicitly to your persistent
volume path, such as `/runpod-volume/elevation-data` for that mounted volume.

Container removal/restart is not a diagnosis. These fixes address code issues
found in this repository, but the reported restart loop still needs actual worker
logs to establish its cause. A Docker build and real RunPod deployment were not
available in this validation environment.

Standalone camera test with your existing ComfyUI service:

```bash
python scripts/generate_wan_video.py /workspace/final.png --output /workspace/arc-test
# If motion screening rejects a direction:
python scripts/generate_wan_video.py /workspace/final.png --output /workspace/arc-test --retry-failed
```

## Validation

Focused tests cover mixed/automatic/None choices, exact reference image changes,
paint-only graph inputs and quotation, static-camera rejection with moving edges
or lighting changes, coherent motion acceptance, two-direction generation/resume,
bounded retries, and real FFmpeg assembly/frame count/return alignment.

```bash
python -m unittest discover -s tests -p 'test_material_choices.py'
python -m unittest discover -s tests -p 'test_wan_arc.py'
python -m unittest discover -s tests -p 'test_video_encoding_smoke.py'
node tests/test_material_selector.js
```

Local tests use synthetic clips and mocked inference. GPU inference, actual WAN
camera adherence and Qwen's visual product fidelity have NOT been tested here.
The full original Linux integration suite was not run in this Windows workspace.
