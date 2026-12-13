# ALEX V22 R14.1 | Reviewing wood at dusk

## Deploy and compare

Download any existing images before redeploying. A temporary worker can lose the entire project on replacement. Update the files in the root of the existing GitHub branch. Keep any local catalogue changes, private settings and external texture sources. Use the normal Dockerfile and launcher. The startup version should be 2026.12.13.v22-r14.1-github. No volume or new model is required.

Keep your existing settings for daylight. For a scene like the third example add the following single setting to the worker before starting a fresh design pair.

~~~dotenv
STUDIO_V22_LIGHTING=soft-dusk
~~~

This requests ambient evening light and a few warm, localized fixtures. It discourages bright glowing outlines, especially around building edges and paving. The default is daylight. These instructions apply to fresh designs. Regenerating materials alone keeps the saved lighting brief and original base design.

## Findings from the supplied examples

The first two images look like a matching design pair. Their sequence and model version were not independently confirmed. The third has different parapets, gate and window placement and was assessed separately. No swatch was supplied to check exact product fidelity.

| Area | Observed difference between images 1 and 2 |
| --- | --- |
| Upper timber panels | Both change from a lighter finish to a dark brown slatted appearance. |
| Gateposts and soffits | Warm finishes remain visually similar. Different lighting, existing dark finishes and genuine omissions are all plausible. |
| Front steps | A dark finish obscures the step edges on both sides of the central wall. |
| Driveway | The dark stone-like treatment reaches beyond the wall surfaces. |
| Lighting | Bright continuous light strips trace much of the architecture. The third example uses more localized lights, with some strong glow near the driveway. |

### What the measurements mean

Comparisons used the supplied 1024 by 768 WebPs as decoded, without registration. Mean absolute RGB differences on a scale of 0 to 255 were 36.8 and 27.9 on the two upper timber samples, 4.6 to 6.1 on three gatepost samples, 2.8 to 5.5 on the soffit samples and 55.8 on the driveway sample. A small difference signals a region worth inspecting. Neither high nor low differences prove which physical product is present.

R14 produced 19 review boxes. R14.1 produced 6 on this pair, concentrated near the front entrances. The revised test looks for repeated peaks and troughs across directional texture, suppresses small and isolated edges, and limits the number of suggestions to eight. A lower count does not establish detection accuracy. There are still false alarms and the shaded soffits were missed. This example informed the thresholds, so it is not an independent benchmark. No user images or building-specific coordinates are in the source archive.

## Changes to the workflow

1. The wood prompt distinguishes fixed wood-faced gateposts from movable gate leaves. It explicitly covers shaded balcony soffits and repeated narrow surfaces.
2. The stone prompt targets vertical cladding. The model is asked to preserve paving, stairs and the driveway. These are text constraints and can still be ignored by the generator.
3. **Fix missed panels** offers **Restore from base** to undo unwanted changes using the saved design pixels. Mark one flat area at a time clockwise from the top left. Mark separate quadrilaterals on each side of a wall. Use **Protect** to preserve the current result inside a marked area, for example around a lamp. Use non-overlapping editable shapes. Selected wood and restore areas can be processed together.
4. Download the separate PNG. The original candidate and project ZIP stay unchanged. Inspect for seams or misalignment where the generator moved geometry or shifted colour. The tool needs the project on the worker, including its saved base and result. A screenshot on its own is insufficient.

## Verification

Run python -m pytest -q for the configured image suite and python -m pytest -q tests for the wider development suite. The latter includes known failures recorded in docs/R12_EXISTING_FAILURES.txt. Run node tests/test_material_selector.js for the editor checks. R14_NOTES.md covers the earlier version.

The tests exercise simulated model calls, local HTTP traffic through the launcher and deterministic pixel checks. There was no Linux Docker build, paid Runpod job or GPU render in this review. Check lighting, finish fidelity and geometry with a fresh pair on your worker.
