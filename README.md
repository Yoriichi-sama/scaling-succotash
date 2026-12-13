# ALEX Elevation Studio V22 R17

Read [the R17 setup and video guide](R17_GUIDE.md) and [the audit](R17_AUDIT.md). Qwen Edit 2511 creates two independent architectural designs. Qwen 2.1 applies the chosen sheets automatically. On either finished image you can request an optional Wan 2.2 MP4. Video inference starts only on request.

For a GitHub build use the root Dockerfile. The six image checkpoints and seven video checkpoints are separate. Check [the temporary worker setup](START_RUNPOD.md) and update the local launcher with the worker. The current browser workflow supersedes earlier version notes. Older queue and CLI entry points remain image-only.

## Existing R11 and R12 projects

Keep your project data, saved designs and catalogue originals. Rebuild from this directory. Use Resume on a copy of an existing project first. R12 fingerprints differ from R11, so Resume may rerun native material jobs and incur GPU charges. Changed SKU sources stop processing. Restore the approved source or use a new project and an intentionally updated catalogue. Saved R11 review records without a bound digest require review. Earlier ZIPs need to be rebuilt before download.

For CPU checks, install the project image dependencies and pytest. Run `python scripts/check_r12.py`, `python -m pytest -q` and `node tests/test_material_selector.js`. The example folder retains its original R11 name so both builds use identical inputs.

## GitHub deployment

Follow [the R17 setup](START_RUNPOD.md). Preserve your existing product images, catalogue and project storage. Keep secrets outside Git.

## Run the first controlled experiment

Use a saved 2511 design and click the existing random comparison buttons (run all seven if all three families have valid catalog files). The archive has catalogue metadata only. Supply actual texture files for each required family. Do not compare different randomly selected swatches as though they were the same controlled test. The all-seven batch shares swatches and seed.

Keep native CFG 1 and 50 steps for the first run. To compare source-latent preservation, set `STUDIO_V22_USE_SOURCE_LATENT=1` and `STUDIO_V22_SOURCE_DENOISE=0.85` and repeat with the same inputs/seed. Alternatively, run the isolated benchmark on a pod with an idle ComfyUI service:

```bash
.venv/bin/python scripts/material_benchmark.py /runpod-volume/elevation-data/projects/PROJECT_ID --option 1 --dims 768 --cfgs 1.0 --seed 777 --steps 50 --source-denoises none 0.75 0.85 0.95
```

Every production attempt now snapshots the actual files uploaded to ComfyUI, prompt and workflow, request identity, raw output and exported candidate in `material_attempts/`. Completed options are not reused by the generation path when selected input bytes, runtime identity or effective material settings change. This is request-level identity, not proof of deterministic inference on arbitrary hardware. Raw candidates remain available even if visual diagnostics warn. The usual UI still displays candidates; a separate metadata status marks them unverified rather than certifying product fidelity. Missing matching material surfaces are not silently invented by the prompt. A selected but absent destination remains an unresolved allocation problem. No references with preserve policy results in an exact copy of 2511 without a GPU job.
