# v18.3 performance changes

See PERFORMANCE.md for current defaults and changes. The original V18 architecture history below describes the initial 25/70/50 configuration; v18.3 defaults to 25/40/50.

# V18 module changes

Source: the latest two-design repository from this conversation (baseline 2026.10.16.3), as confirmed by the user. The other direct-2.1 edition remains supported for saved projects. V18 upgrades the same application rather than replacing it.

| Module | Changes |
|---|---|
| `studio/prompts.py`, `prompts_v18.py` | Working cleanup text unchanged; expanded questionnaire; complete-building theme prompts and two directions; material-role prompts; exact requested WAN prompt pair |
| `studio/pipeline.py`, `v18.py` | V18 orchestration, 25/70/50 stages, fresh persisted seeds, bounded duplicate and material retries, hash-bound successful checkpoints, independent rounds, one selected WAN output |
| `studio/workflows.py` | Native Qwen 2511 and 2.1 graphs, model-specific precision, one product per pass, KV cache off, telemetry graph nodes, 60-step WAN without four-step adapters, 113-to-112 frame trim |
| `custom_nodes/studio_precision` | FP32/BF16 diffusion loader that checks actual dtype; CUDA peak and stage timing instrumentation |
| `studio/materials.py` | Distinct primary/secondary products from available catalogue, soft theme/palette/finish compatibility weighting, saved assignments, missing-product skips |
| `studio/localization.py` | Protected/ambiguous-mask exclusion, connected regions, no artificial secondary zoning, context crop capped at 1280, grid padding and inward-only mask compositing |
| `scripts/v18_vision.py`, `studio/vision_runtime.py` | Actual local GroundingDINO/SAM inference plus Qwen3-VL semantic mask review, geometry/completion/product/diversity checks, isolated process lifetime, hash-bound review cache |
| `studio/comfy.py` | Preserve loader cache across related jobs, phase-boundary release, per-job diagnostics and existing submission/download recovery |
| `studio/video_processing.py` | Real FFmpeg reverse and concatenation, FFprobe frame/FPS/resolution/codec checks, hash-based postprocessing reuse, atomic output writes |
| `studio/webapp.py`, `web/app.js`, `web/index.html` | Preserve website and styling; eight building groups, status/warnings, saved base designs, one selected showcase, three video downloads; no manual masks or zoning |
| `studio/delivery.py`, `quality.py`, `storage.py`, `preview.py` | Client image/video ZIP allowlist, aliases, validated exports, prompts/seeds/sampling diagnostics, report image links fixed for extracted ZIPs; debug masks remain private |
| Setup scripts/downloaders | Isolated vision environment, segmentation snapshots, missing transfer-helper fallback, compatible existing-weight reuse, checkpoint hashes, authorized 2.1 source overrides, Pod preflight |
| Tests | Existing regression suite retained; V18 pipeline, localized compositing, duplicate retry, datatype refusal, large crops, downloads, protected output hashes and real FFmpeg tests added |

The existing `web/app.css` and all bundled product assets are unchanged. No downloaded weights or user projects are deleted. Local GPU job scheduling remains serial; this release does not add a multi-upload queue.

The old four-step Lightning adapters remain in model storage and legacy video graphs. V18 explicitly bypasses their graph nodes for the requested 60-step base-WAN schedule, avoiding an incompatible acceleration configuration. The original aspect-aware video size calculation is retained (about 400k pixels, multiples of 16); it does not force a portrait building into a 736×544 crop.

Existing material-report recovery, relative-weight normalization, separate structural checks, and explicit unavailable-area explanations are retained. A false structural judgement can still withhold area; this is reported rather than silently overriding the model or inventing dimensions.

## Cleanup preservation

SHA-256 of the exact UTF-8 cleanup prompt:

`d41dd082c009a7c8d474544818bc71b040ae24be1aa2f33feea815d774f94ad4`

A regression test checks this literal hash. Cleanup remains 25 steps and retains the previous removal instructions for site clutter, props, protruding rebar, markings and overlays while protecting permanent structure.

## Remaining visual limitations

Segmentation and semantic review can misclassify finishes or miss small accents. Product conditioning is generative, not deterministic manufacturer-pattern projection. The compositor guarantees unchanged pixels outside the selected masks, not correct architecture inside them. Masks and model reviews are stored for inspection. Geometry, full exterior completion, exact texture match and photorealism need validation on actual building/product photos on the target GPU before client production use.
