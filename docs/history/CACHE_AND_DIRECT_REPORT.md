HISTORICAL RELEASE NOTE — retained for older saved projects.
For new V18 projects, use README.md and RUNPOD_SETUP.md.

# Output review and two workflow editions — 16 October 2026

Reviewed `deliverables.zip`, project `20261016-133216-c26f921b`: cleanup, both 2511 designs, both 2.1 outputs and the saved generation details.

## Findings

- Design 2 already contains a large decorative picture border and added landscaping in `design_2.png`, before Qwen 2.1 runs. The 2.1 output inherits them. Design 1 also changes surroundings, lighting and some opening details. These are generative interpretation/structure-preservation failures, not evidence of a partially downloaded image.
- In this ZIP, the 2.1 outputs visibly add dark marble/stone-like finishes and change wood surfaces. Their recorded mean RGB changes are 8.4481 and 7.9742; strong changed pixels are 7.6349% and 6.2288%. Unlike the earlier images-3.zip, these are not near-copies. That does not verify exact product identity or good placement.
- Saved settings confirm 25 cleanup steps, 40 steps for each 2511 design, and 40 steps for each 2.1 material pass, all full denoise. Both 2.1 reference caches were already `off`, with BF16 model, encoder and VAE. The failure cannot be attributed to INT8 or an enabled reference cache from this evidence.
- The archive contains one project and no GPU memory traces or process-order logs. It cannot establish quality deterioration after repeated runs, a memory leak, or stale ComfyUI node results. A fresh-process comparison with the same input, seed, products and versions is needed to isolate a cache issue.

## Runtime memory changes in both editions

Startup now passes `--cache-none`: ComfyUI executes nodes again for each new submitted workflow instead of retaining node results. This costs speed. See the [official cache option](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy/cli_args.py).

Before each new job, including explicit retry, the client checks that the engine is idle and requests `/free` with model unloading and memory freeing. It requests release after downloaded outputs and known inference failures too. Busy jobs are not interrupted. A completed output remains saved even if its post-job release request fails; the next submission retries release.

`/free` is asynchronous: the worker processes flags, unloads models and resets execution caches. An HTTP success is an accepted request, not a verified zero-memory reading. See [worker handling](https://github.com/Comfy-Org/ComfyUI/blob/master/main.py) and the [API route](https://github.com/Comfy-Org/ComfyUI/blob/master/server.py). Restart `start.sh` once after upgrading to activate `--cache-none`; restarting the engine also gives a fresh process.

Qwen 2.1 reference KV caching remains off for new jobs. This is separate from ComfyUI's node cache; [the Qwen node](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_qwen.py) describes off as recomputing the prefix. Existing saved workflows retain their cache choice when resumed.

`bash clear_cache.sh` requests an idle-engine reset manually. It acquires the app's GPU lock and refuses while another studio session or engine job is busy. No project, output, model weight, Hugging Face download cache, history or checkpoint is deleted. A resumed job with a known ID is recovered without clearing a running engine.

## Editions

1. Existing workflow: `elevation-studio-cache-reset.zip`, or overlay `cache-reset-update.zip` for the preceding cleanup release. Keeps 2511 cleanup + two 40-step 2511 designs + two 40-step BF16 material passes. Adds runtime cache controls and a short no-border/no-added-scenery design instruction.
2. Separate repo: `elevation-studio-direct21.zip`. Default workflow is 2511 cleanup only (25 steps), then two independent Qwen 2.1 BF16 designs (60 steps each). Each sees the same cleaned photo first, then a different saved random set of wood and marble references. The prompt asks for a complete elevation using questionnaire answers, paint/plaster/ACP and selective product accents without a percentage quota. It does not require an existing finished facade.

The direct repo retains the website questionnaire, optional blank name text, no-logo and construction-cleanup prompts, material estimates, refresh, individual image downloads, ZIPs and 9/12/15-second video. It has no separate pre-material design images; the two `option_*.png` files are the designs. Old projects remain readable and resume their original workflow. Generate a new round to use the direct workflow; compatible verified cleanup is reused.

## Validation and remaining limits

153 local automated tests pass per edition. Model calls are simulated; tests cover ordering, input references, 25/60 steps, BF16, cache requests, busy refusal, failure/retry/resume, downloads, refresh and unchanged previous projects. Browser checks verify the direct result view and save controls. Archive integrity and overlay checks are included in packaging.

No live GPU comparison was available. More steps and cache resets do not guarantee better design, exact texture identity, or fixed geometry. The new direct workflow is an alternative to test, not a proven visual-quality cure. Physical material areas still require usable scale clues and a compatible structure check; no missing measurements are fabricated.
