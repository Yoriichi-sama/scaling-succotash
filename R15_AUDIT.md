# R15 · Devil’s advocate review

13 December 2026 · Compared with the 33 findings in the supplied R14.2 audit. Implementation base was the R14.3 full source. Status below refers to this source and offline checks, not an installed RunPod worker.

**Release decision** — Suitable for supervised concepts and testing guided sheet layouts. Withhold claims of automatic exact product matching, architectural accuracy and guaranteed coverage across all buildings.

## What the tests establish

| Run | Result |
|---|---|
| Configured image workflow | 195 passed in 85.85 seconds |
| Five Node test scripts | All passed |
| Broader repository run | 315 passed, 56 failed, 26 subtests passed in 133.72 seconds |
| New failure names versus R14.2 | 0 |

These suites overlap. The broader run started before the final preview builder test was added. That test passed in the configured run. All 56 failure names are listed in R15_EXISTING_FAILURES.txt. The main legacy groups involve estimates, scale, video and older web or pipeline behaviour. Earlier tests for the version, Solid Colour wording and previous fixed destinations were updated to match the new interface. No legacy test was suppressed.

The 686 design briefs cover both alternatives for seven finish combinations across 49 subtypes in eight building categories. This is a cross-product of software inputs. No new GPU render was made. A three-sheet fixture verified every changed pixel in both guided outputs and a protected opening. A deliberately different preview colour verified that the chosen original reached the processing path. The JavaScript tests use DOM stubs. Full browser layout, real traffic, external downloads, a Docker build and production GPU output remain unverified.

## Findings against the old audit

| ID | Current status | Evidence or remaining work |
|---|---|---|
| 01 | Fixed for repeat submissions | Fixed seeds now control stage seeds and the browser combination draw. Fresh rounds intentionally vary. |
| 02 | Partial | Blocked designs cannot enter the same failing browser resume loop. A fresh pair is available. Retrying just the rejected sibling remains open. |
| 03 | Fixed in browser | Rejected options are returned in the snapshot. The new-round action is reachable without final images. |
| 04 | Partial | Tested rollback on KeyboardInterrupt and ordinary exceptions. Hard process termination, deleted workers and lost storage can still discard live files. |
| 05 | Improved | Per-channel tints and exposure-only changes trigger review. No pixel heuristic certifies a product. |
| 06 | Partial | Brightness-only and inverted copies now fail the base check. Real window positions and floor counts require comparison against the original. |
| 07 | Controlled in guided mode | Only marked pixels are editable during projection. Automatic full-frame edits can still affect paint, doors and fixtures. |
| 08 | Partial | Guided rotation and local shading support manual correction. Grain, reflectance and lighting remain approximate. |
| 09 | Improved | The four synthetic brown, dark, grey and pale stripe fixtures trigger screening. Repetition can also be non-wood, so hints stay advisory. |
| 10 | Open for automatic segmentation | The default build has no semantic segmentation model. Optional vision hints must be validated. Guided placement bypasses inference for material application. |
| 11 | Partial | No mandatory balcony, entrance pier or ground-floor wall. Guided mode requires all selected families to be marked. Automatic edits may still miss a destination. |
| 12 | Corrected description | All None in preserve mode keeps the base. It does not remove existing cladding. |
| 13 | External dependency | Original product files remain external. The picker shows active files and has an explicit catalogue load action. |
| 14 | Addressed for browser | Load catalogue from Drive can refresh a partial catalogue. Missing families are reported. No automatic network request on schema reads. |
| 15 | Improved | Explicit family folders take precedence. An isolated 50 substring no longer implies wood. Ambiguous flat archives need labelled directories. |
| 16 | Improved | Conflicting files are rejected during import. Identical repeats are skipped. Back up custom catalogue metadata before bulk imports. |
| 17 | Partial | Workflow order is reconstructed for unique reference hashes. Repeated byte-identical references remain ambiguous. Check per-stage sampling values. |
| 18 | Fixed for tested reports | The server checks the stored report digest before returning alignment actions, panel hints and finish evidence. |
| 19 | Improved | Vision confidence is included in the material cache identity. External model version pinning remains incomplete. |
| 20 | Partial | Pure review modules were removed from inference identity. Shared orchestration and prompt changes can still invalidate it. |
| 21 | Improved | A small displaced feature is checked even when mean patch difference is low. Low-contrast movement can still escape. |
| 22 | Diagnostic only | A framing adjustment remains an optional copy. It cannot verify structural integrity or prevent movement during generation. |
| 23 | Open | The paint and solid-colour plans guide appearance. Actual rendered paint contrast is unmeasured without trustworthy wall labels. |
| 24 | Improved | Comparisons now apply native material and independent finish checks. They still do not certify SKUs. |
| 25 | Intentional | Fresh pairs preserve exact swatches. New projects allow exact choices, mixed Auto or random selection. |
| 26 | Improved | Catalogue controls refresh after a first download. An explicit reload is available. |
| 27 | Open | Temporary RunPod storage is disposable. Download the ZIP and corrected PNGs before replacing a worker. |
| 28 | Improved | Project history uses summaries instead of validating every archive on each poll. Opening a project still performs integrity checks. |
| 29 | Open | A fully pinned build and GPU model inventory comparison remain outstanding. |
| 30 | Open | Uncertain submissions are never automatically replayed. Check saved projects after an interrupted response. No durable cross-worker deduplication. |
| 31 | Open | No automatic deletion of previous designs, failed attempts or backups. Monitor free space and export before manual cleanup. |
| 32 | Disclosed | Both suites were run. Remaining historical failures are listed separately. Disabled features were not restored simply to pass legacy tests. |
| 33 | Open | No real-world GPU fidelity benchmark was available. The following test is required before claiming automatic coverage. |

## Real-image release test

Use independent source photos for a single-storey house, a narrow row house, a glazed shop, a tower, a warehouse with open bays, a school, a hospital and a mixed-use building. Include oblique camera angles and pale, grey, dark and similar-coloured swatches. Test all three families individually and together. Save the original, both bases, candidate images, SKU references, project ZIP and model revisions.

Have a reviewer outline eligible surfaces and protected regions before seeing the edits. Record missed surfaces by family, incorrect placements, geometry changes, light and paint drift and product resemblance. Compare guided outputs with their base and require zero changed pixels outside the allowed masks. For automatic generation, manually inspect colour-only matches and every missing or unverified finish. A geometry warning, ambiguous sheet identity or an unreviewed opening blocks client approval.