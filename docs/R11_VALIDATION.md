# V22 R11 engineering review

My provisional engineering rating is 7/10 against the audit's subjective 6.5/10 baseline. The improvement comes from shipping explicit placement in the browser, validating geometry and input identity, and reproducing the failure cases. Automatic placement and native SKU accuracy remain unscored in R11. The audit's visual scorecard requires actual GPU results and independent review.

## Test evidence

| Check | R10 | R11 |
|---|---:|---:|
| Configured pytest suite | 80 passed | 91 passed |
| All tests under tests/ | 200 passed, 57 failed | 211 passed, 57 failed |
| Additional subtests passed | 26 | 26 |

Both runs used the Windows lock implementation in studio/storage.py. The same 57 test IDs failed in both full runs, including disabled video and reporting paths, estimates, scale and older pipeline behavior. See R11_EXISTING_FAILURES.txt. The full repository is not green. Run python -m pytest -q for configured tests and python -m pytest tests -q for all files. Comfy generation is simulated in those tests. The JavaScript selector and editor tests ran under Node with a simulated DOM. Run node tests/test_material_selector.js. No live browser, Docker or A100 inference was tested. Local Python was 3.11.9 with OpenCV 5.1.0, outside the deployment pin of OpenCV 4.x. Recheck in the image before deploying.

## Measured example

The 750 by 563 design comes from the left image on page 3 of the supplied audit. It is a reduced copy. The wood sample is a normalized ALW-5054 CMYK TIFF from the local ALW-5054 materials archive. The ACP control is a synthetic blue-grey swatch. Neither identifies the original selections. The catalogue in the input ZIP lists 24 wood and 34 ACP entries, zero marble, and contains no corresponding textures.

The four manually drawn panels cover 11,123 wood pixels and 3,011 ACP pixels. A separate comparison of decoded images found 14,134 changed pixels and zero outside the supplied regions. The CLI rerun reproduced the SHA-256 in examples/r11/filtered.json. Inspect base.png and filtered.png side by side. The example deliberately tests boundaries. Flat ACP shading and seams still need visual review.

## Scope of the changes

- The web regeneration path accepts a base-bound surface map. Projection uses normalized swatches. The native generation and seven-case comparison paths still use Qwen. No guessed regions or automatic retries.
- Convex surfaces sharing boundaries use first-owner priority. Interior overlap, self-crossing, invalid rounding, missing families and mismatched bases fail. Non-convex touching candidates are conservatively rejected. Protected polygons take precedence.
- Independent candidate mode checks unchanged background pixels, rejecting unrelated images and the tested translation. This conservative threshold can reject legitimate lighting changes or miss local drift. It does not register or warp candidates. The old solid-image positive fixture now preserves its background. An unrelated-image test explicitly checks rejection.
- Request identity includes per-option seeds, geometry, preprocessing, source and reference hashes, map content and implementation hashes. Runtime identity still depends on the available inventory. Existing R10 fingerprints may need regeneration.
- Docker defaults keep optional vision and protection disabled. Provision the runtime and validate its behavior before opting in. Product semantics, physical scale, fully automatic segmentation, photographic lighting and checkpoint verification remain open.

## Next evaluation

Use a fixed saved base, the same real references and the same seed across the seven combinations. Record all failures and no-ops. Reject unexpected text or changed protected areas separately. For blinded review use the audit weights of 30% texture and colour, 25% placement, 20% structure, 10% illumination, 10% photorealism and 5% boundaries. Report the sample count and per-family results.
