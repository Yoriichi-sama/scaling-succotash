# V21 — independent designs and Lightning video

## Current workflow

1. Cleanup: original prompt unchanged, Qwen2511 BF16, 25 steps.
2. Design A then design B: independent BF16 jobs, 70 steps each, different prompts and seeds. Neither uses the other design as input. Both use the cleaned image. New rounds ignore old batch=2 preferences.
3. Materials: separate Qwen2.1 BF16 jobs, 45 steps each; all chosen product references in one pass per design. No material percentage quota.
4. Choose the final design for video. No visual-review gate.
5. WAN2.2 Lightning: 241 model frames (trimmed to 240 output frames), 736×544, 16 FPS. Four total Euler steps, high stage 0–2 and low stage 2–4, CFG 1. Both correct I2V Lightning LoRAs have strength 1. Existing FP8 stored WAN weights are reused with BF16 compute; they are not full BF16 storage checkpoints.
6. GPU RIFE inserts intermediate frames (479 frames at 32 FPS). FFmpeg resamples to 25 FPS while keeping the source duration within one delivery frame. Forward and reverse are 375 frames each; final loop is 750 frames / 25 = 30 seconds. WAN is not run for the reverse or FPS conversion.
7. Optional material estimate: use the website's report button. Qwen3-VL reads original-photo scale clues and both finished designs. Outputs include finish shares, approximate m²/ft² ranges and cladding waste where scale and geometry support them. Missing scale is explained, never replaced with fabricated dimensions. Reports do not approve/block generation.

Saved base A/B and material A/B images remain available on the website and in the output ZIP. The commercial prompt continues to complete architecture from the frame, keeping structural dimensions and view.

70 steps is the requested setting, not a quality guarantee. The reported broken second batch output does not prove cache corruption. This release removes batch generation and tests independent graph inputs, seeds and saves; actual visual improvement must be checked on the GPU.

## Existing Pod update

Do not replace source during an active generation. Finish current jobs first. The ZIP updater backs up modified application files and preserves .env, models, products, projects and virtual environments. It does not stop services. New Python code and custom nodes take effect after a planned restart; live workers cannot safely hot-reload this upgrade.

Upload the update ZIP, then:

```bash
cd /workspace
unzip elevation-studio-v21.4-video30-update.zip
python3 elevation-studio-v18-update/apply_update.py /elevation-studio-pod
cd /elevation-studio-pod
.venv/bin/python scripts/enable_direct.py --design-steps 70
bash setup_video.sh
bash setup_vl.sh
```

`setup_video.sh` installs Frame Interpolation while constraining PyTorch, TorchVision and TorchAudio to their installed versions. It reuses existing WAN weights/LoRAs. It does not run the plugin's broad installer or replace CUDA. RIFE weights download on first use. `setup_vl.sh` uses an isolated analysis environment and reuses its existing CUDA Torch installation when valid. The first report setup downloads Qwen3-VL weights if missing.

After jobs finish, restart ComfyUI and the web application in their existing terminals (Ctrl+C, then the commands below). Do not launch duplicate services on port 8188. Keep your existing Cloudflare service/tunnel configuration.

Terminal 1:

```bash
cd /elevation-studio-pod
bash start.sh
```

Terminal 2:

```bash
cd /elevation-studio-pod
set -a; source .env; set +a
.venv/bin/python scripts/check_install.py
bash run.sh
```

The preflight checks Lightning node availability, correct LoRA names and Euler support. Missing files/nodes stop with an error; no standard-WAN fallback is automatic. Inspect Comfy's startup log if RIFE is unavailable.

Use **Generate 2 new designs** for the 70/45 independent image pipeline. Resume retains old saved image graphs. To keep completed old designs and enable Lightning before any video has been started:

```bash
.venv/bin/python scripts/enable_lightning.py /workspace/elevation-data/projects/YOUR_PROJECT
```

The helper backs up project.json and refuses to overwrite a saved video job. It does not regenerate images. The estimator panel is also available on existing projects.

## Fresh GPU Pod

Extract the full ZIP, enter elevation-studio-pod, copy .env.example to .env and run `bash setup.sh`. Then start the two terminals above. Weights are downloaded/reused, not bundled in the ZIP. See setup.sh for the supported Linux NVIDIA environment.

## Video prompt and memory behavior

The default is the requested lower-diagonal to opposite-upper-diagonal sweep, then a subtle arc toward the adjacent end. Building preservation takes precedence over motion complexity. The website has an optional video prompt field; blank uses this default. DEFAULT_NEGATIVE handling is retained, but CFG 1 does not provide strong negative-guidance control.

The 241-frame sequence uses overlapping 81-frame context windows with 16-frame overlap to bound attention memory. FreeNoise is disabled. Enhanced/intelligent block swapping is not used. Four is the diffusion schedule length; each step evaluates multiple temporal windows, so cost is higher than a short clip. Initial swap count is zero, ordinary SDPA remains the attention default, and existing Torch/CUDA are retained. Confirmed CUDA OOMs retry with 4 then 8 swapped blocks and staged offloading, keeping the seed. All other failures stop for explicit retry. Successful video generation occurs once; an OOM retry can necessarily repeat incomplete inference. Saved forward/interpolation outputs survive later failures.

The full selected image is padded to 736×544 instead of cropped or stretched. Different aspect ratios can produce borders. GPU RIFE can still introduce artifacts; inspect facade edges before client delivery.

## Files and measurement

Client videos: forward.mp4, reverse.mp4, final_loop.mp4, all H.264/YUV420p at 25 FPS. showcase.mp4 remains the website player alias. The raw 16-FPS source and 32-FPS interpolation stay in the project for retries but are not the delivered forward video.

Operator diagnostics:
- video_benchmark.json: actual WAN invocation, interpolation invocation and encoding wall times. Reused stages are cache retrieval times, not fresh generation benchmarks.
- video_gpu_samples.jsonl: nvidia-smi utilization/memory samples when available.
- DATA_DIR/gpu-telemetry: CUDA allocated/reserved peaks for instrumented WAN jobs, plus Comfy execution logs. GPU utilization polling is not allocator peak measurement.
- state/*_workflow.json: exact submitted graphs. attempt_history/video_oom preserves failed attempts.

No A100 benchmark or visual acceptance run was possible on the development Mac. The plan's 3–8 / 5–12 minute targets are unverified. Tests cover graph wiring, independent seeds, bounded OOM recovery, resumed processing, archive contents and real FFmpeg frame count/rate/duration. GPU RIFE, WAN output quality and installed-wrapper compatibility require the Pod preflight and a live generation.

The previous non-Lightning builder remains in studio/workflows.py for saved old projects. wan/backups contains its source and template. There is no silent fallback.

Sources checked for this implementation:
- https://huggingface.co/lightx2v/Wan2.2-Lightning
- https://github.com/kijai/ComfyUI-WanVideoWrapper
- https://github.com/Fannovel16/ComfyUI-Frame-Interpolation
- https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite

## Regenerate only the video with 241 model frames (trimmed to 240 output frames) / 25 FPS

After applying V21.4, stop run.sh while keeping start.sh running. Archive the old video without changing any generated images:

```bash
cd /elevation-studio-pod
.venv/bin/python scripts/enable_lightning.py /workspace/elevation-data/projects/YOUR_PROJECT --new-video
bash run.sh
```

Refresh the page, select a design and create the video. Do not Resume the old clip expecting different settings. Existing unmodified projects continue using their recorded 89-frame/30-FPS settings on Resume. No new weights or RIFE installation are needed if V21.1 video already ran. The legacy enhanced-block-swap preflight fix is included.

Increasing frames extends the generated clip to 15 seconds at the same 16-FPS WAN sampling rate; it does not increase native temporal sampling density. Four Lightning steps were already configured. These changes do not establish that geometry warping was caused by interpolation, and no visual improvement is guaranteed.
