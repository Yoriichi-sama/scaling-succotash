HISTORICAL RELEASE NOTE — retained for older saved projects.
For new V18 projects, use README.md and RUNPOD_SETUP.md.

# Material generation diagnosis — 16 October 2026

This is the earlier material-generation diagnosis. The later cleanup/no-logo update is documented in CLEANUP_NO_LOGO.txt.

Reviewed: `images-3.zip`, project `20261016-064625-664d2066`, including original, cleanup, both 2511 designs, both final images, product samples and material reports.

**The material pass barely changed either design. The unfinished appearance of option 2 begins in its 2511 design. BF16 failure or stale GPU cache is not established by these files.**

## What the supplied images show

| Comparison | Mean absolute RGB change, 0–255 | Pixels with strong difference | Finding |
|---|---:|---:|---|
| Design 1 → final 1 | 2.3166 | 0.0676% | Very similar finish colors, textures and layout; no convincing application of the supplied dark marble samples |
| Design 2 → final 2 | 2.4086 | 0.1404% | Near-copy appearance; unfinished-looking entry/lower-wall surfaces remain |

The measurements compare all pixels, including sky and ground. “Strong difference” means luminance of the absolute RGB difference exceeds 25/255. These numbers are image-change diagnostics, **not material coverage or accuracy measurements**. Both files differ in pixels, so they bypassed the old exact-copy check. They are valid, complete 1024×768 PNGs; this is not an incomplete file download.

The incomplete-looking lower facade is already visible in `design_2.png`; Qwen 2.1 largely carries it forward. It cannot be attributed solely to the second material pass. The first design is more finished, though both need comparison with the cleaned building for geometry and practical construction details.

The report calling some grey surfaces “marble / stone” is not proof that your particular marble product was applied. Qwen3-VL estimates finish categories and approximate areas; it does not verify catalogue product identity.

## Code findings and confidence

1. **Confirmed prompt conflict.** The last shipped product prompt said to apply marble only “within the designed stone accent.” The simplified 2511 prompt no longer required a stone accent. When one was absent, the material instruction had no clear target. It also restricted wood to existing wood accents and prohibited enlarged cladding areas. The combination can encourage minimal edits.
2. **Confirmed departure from native 2.1 editing.** The latest release defaulted to a source-image VAE latent at denoise 0.60, instead of the native encoder's empty latent with full denoising. This retains much more of the design at sampling start. It is a plausible contributor to near-copies, but a GPU comparison is still needed to establish causality for this job.
3. **Sampling was conservative.** The shipped defaults were 25 steps for each design and material pass, and 0.85 design denoise. The ComfyUI example does use 25 steps, so 25 alone is not evidence of a broken configuration. Qwen's official examples use 40. Increasing steps and fully denoising gives the model more opportunity to complete surfaces; it cannot guarantee a better composition for every seed.
4. **No demonstrated BF16 fault.** The graph points to the BF16 image model and BF16 text encoder with the matching VAE. BF16 is supported in Qwen's own example. There is no basis here to switch back to INT8 or assume the larger precision caused the issue.
5. **No demonstrated stale-cache fault.** The previous native reference KV cache used `auto/default`, which caches reference computation rather than intentionally reusing a previous output image. This ZIP has no runtime log or saved workflow, so a particular ComfyUI revision, cache defect, actual loaded weights or VRAM issue cannot be ruled out. The two base designs are visibly different, not a repeated cached image.
6. **Confirmed detection gap.** Exact pixel equality was the only unchanged-output test. Tiny color/texture differences passed as a completed material stage, without any visible review notice.

The provided ZIP does not include `project.json`, workflow checkpoints or the Pod log. Its summary matches the latest workflow, but exact runtime settings cannot be proved from the exported PNGs. The code settings above describe the last shipped release, not recovered metadata from this particular run.

## Fixes in build 2026.10.16

- Keep Qwen Image 2.1 BF16, its BF16 text encoder and matching VAE. Keep CFG 1 and Euler/simple; these match the native edit path.
- New 2.1 passes use the **native encoder's empty latent, full denoising, 40 steps**, with the corresponding design as image 1 and product references after it. Original canvas dimensions are retained.
- Disable the 2.1 reference KV cache for this troubleshooting profile. This removes that variable and can make generation slower. It is not a finding that the cache was defective.
- Remove the existing-stone prerequisite. Request visible wood and marble on suitable existing surfaces, retain paint/ACP and building geometry, and allow unused candidate samples. There is no percentage quota, minimum area or instruction to cover the whole facade.
- New 2511 designs use **40 steps and full denoising**. Add only one completion sentence to the short building-type/theme prompt. Each design independently references the cleaned image, with its own seed.
- Detect near-copy material results and show a review warning on the website. Retain the images for comparison and download. The check is deliberately not a product classifier: small valid edits may warn; lighting or geometry changes can pass without applying products.
- Include `generation_details.json` in both output ZIPs. It contains actual saved stage prompts, sampling, model filenames, reference order and image-change diagnostics, without raw checkpoints, private web tokens or machine paths.
- Keep both original designs, save buttons, random product choices, area reports, video and previous design rounds.

### New example design prompt

> Create a front elevation design for this residential independent house in a warm modern theme. Finish all visible facade surfaces as one coherent, buildable design. Keep the building structure, size, openings and camera angle unchanged; no zoom or crop.

### New example product prompt (two woods, two marbles)

> Edit <image1>: replace facade accent finishes using woods <image2>, <image3> and marbles <image4>, <image5>. Show both wood and marble on suitable existing surfaces, even where no stone is currently present. Choose complementary samples; not every sample must be used. Match their colors, grain and veins; omit labels. Keep most walls painted and retain ACP, lighting and signage. No added panels or changed openings. Keep the building structure, size, openings and camera angle unchanged; no zoom or crop.

## Applying the update

Upload `material-generation-update.zip` to `/workspace`. After the current generation finishes, stop the website with Ctrl+C, then run:

```bash
cd /elevation-studio-pod
unzip -o /workspace/material-generation-update.zip -d .
cat VERSION
bash run.sh
```

Use your actual app directory if different. Keep `start.sh` running. This update needs no new weights or dependency installation on the current working BF16 Pod. Do not clear models, project data or download caches.

Reload the website, open this project and click **Generate 2 new designs**. This uses the new settings with a new seed and keeps the previous round. **Resume / retry deliberately uses the saved old workflows and will not convert a completed old result to the new settings.** A new upload also uses the new profile; use it if cleanup itself needs to be redone.

For a fresh Pod, use `elevation-studio-material-fix.zip` and `NEW_POD_SETUP.txt`.

## Verification and remaining limits

139 local tests cover the pipeline, correct per-option reference wiring, native/legacy latent paths, retention, retry/resume, near-copy warnings, diagnostic exports, area reports and website HTTP behavior. Browser checking verifies the warning is visible. Model execution in those tests is simulated.

**No live GPU generation was performed here.** The code fixes are verified; improved visual output, correct product identity and exact camera/structure preservation still require a new Pod run. Full denoising may allow more geometry drift; reference conditioning and prompts are not a mathematical structure lock. Compare each result against cleanup and its product swatches before accepting it.

## Primary sources checked

- [Official Qwen Image 2.1 model card and BF16 editing example](https://huggingface.co/Qwen/Qwen-Image-2.1) — uses 40 inference steps.
- [Official ComfyUI Qwen 2.1 edit template](https://github.com/Comfy-Org/workflow_templates/blob/main/templates/image_qwen_image_2_1_image_edit.json) — native reference latent, CFG 1, reference tokens, canvas guidance and step guidance.
- [ComfyUI Qwen node implementation](https://github.com/Comfy-Org/ComfyUI/blob/master/comfy_extras/nodes_qwen.py) — empty latent matches first reference; cache off recomputes the prefix, default storage is lossless.
- [Official Qwen Edit 2511 example](https://huggingface.co/Qwen/Qwen-Image-Edit-2511) — 40 steps and CFG 4.
