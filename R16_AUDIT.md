# ALEX Elevation Studio V22 R16
## Review of the R15 regression · 13 December 2026

**Decision** — R16 is a candidate for a supervised RunPod comparison. The automatic workflow is restored in the browser and worker. Real GPU render quality remains unscored.

### What went wrong

In the submitted examples, Design 1 has extensive timber across the walls and outer frame. Both designs have dark, unfinished-looking openings and a bare approach. The third screenshot shows the R15 panel editor with an incomplete polygon. It is a control screen, not a third design. An unfinished drawing was irrelevant to the automatic workflow you wanted.

In R15, the worker path corresponding to that screen stopped after cleanup and two design jobs. It saved the bases and waited for manual projection, so automatic Qwen 2.1 edits never started on that path. New rounds inherited this setting. The screenshot establishes the waiting state. It cannot establish how the checkbox became enabled or which model produced each texture.

R15 also replaced the long R14 architectural completion instructions with a shorter preservation brief. It asked the model to keep open bays, omitted explicit completion of residential doors, glazing, paving and landscaping, and requested large, legible finish areas. This is consistent with the visible problems. The exact live workflow, seed and original photo were unavailable for a controlled GPU comparison.

R14 already included some finish-family text. R15 also supplied details such as the solid shade through text. The graph used one building image for 2511. Product images did not enter that graph. A literal R14 rollback would have retained selected finish text. This is why the R16 architecture prompt intentionally differs.

### What changed

| Area | R16 behaviour |
|---|---|
| 2511 controls | Unchanged R14 cleanup prompt, graph builder and design negative prompt. Both original R14 option variations restored. Standard settings remain 25 cleanup steps and 70 design steps per base. |
| Architectural completion | Restored the R14-series instructions for finished entrances, windows, glazing, broad painted surfaces and site presentation. Kept separate building-use instructions for shops, service bays and other nonresidential access. |
| Product isolation | Only building type, subtype, theme, paint palette, sheen and lighting are available to the 2511 design prompt. Changing finish family, swatch colour or product ID cannot add sheet instructions. A base can still contain model-invented decorative finishes. |
| Browser | Removed manual placement, drawing tools and map submission. Retained Auto, exact choices and two WebP views. Results precede additional controls. Extra comparison jobs remain collapsed. |
| Automatic materials | Each accepted base is passed to Qwen 2.1 with its own selected original references. The normal pair uses two separate 50-step edits by default. Finish instructions target distinct accents, preserve broad paint and keep paving and openings separate. |
| Regeneration | An unchanged sheet retains its existing selection per design. Only changed families are submitted. Reapplying materials keeps both base files. A new pair carries forward saved sheets without inheriting a manual gate. |
| Existing projects | An explicit Resume on a surviving R15 waiting project uses accepted base files and fills missing outputs. A fresh pair is the right choice to replace disliked R15 bases. Loading the project alone does not start inference. Old explicit projection APIs remain for compatibility outside the main UI. |
| Error handling | Blocked base designs still require a fresh pair. An unchanged or ambiguous material result carries a review warning. Fixed the local launcher's handling of a rejected small POST so Windows can receive the HTTP response. |

### Verification

- Before changing R15, four new regression checks failed on sheet isolation, architectural conditioning, manual controls and saved-project recovery. The updated tests cover these paths plus partial delivery and a launcher-to-worker HTTP round trip.
- The fixed-seed comparison checked the three 2511 graph submissions with wood alone and with all three finishes. It normalized project paths and the synthetic engine's job-dependent cleaned filename. Each graph had one image input. The finish graphs received their own reference lists.
- Across 49 subtypes, seven combinations and two options, the test compared 686 architectural briefs against briefs without a finish plan. This measures input independence, not visual performance.
- In a separate cross-version exercise the original R15 worker created a waiting project using a simulated image engine. R16 resumed that directory, kept both base hashes and the selected sheets, submitted two automatic material jobs and delivered the ZIP.
- A real local HTTP launcher and worker with simulated inference ran a first pair, a fresh pair and a materials-only update. The run submitted 5 + 4 + 2 graphs. After removing wood, both retained Marble and Solid Colour. ZIP contents matched saved base and final files.
- The configured image suite passed **202 tests**. The five JavaScript test files passed, as did two standalone submission and reconnect checks. Both Python startup probes passed on separate local health and application ports.
- A broader run before the last two targeted cases recorded **321 passed and 56 failed**, plus 26 passing subtests. All 56 failing test names matched the R15 baseline. See R15_EXISTING_FAILURES.txt. The groups cover 23 estimate tests, 14 pipeline tests, seven web tests, seven scale tests and five older workflows. Counts across runs overlap.
- Historical assertions that required product-specific 2511 text or manual waiting were changed to enforce the opposite contract. The explicit projection API retains separate protected-pixel coverage.

### Remaining release checks

The browser tests used JavaScript DOM fixtures. Chrome did not launch in the test environment, so live layout and end-to-end browser interaction remain unverified. No Docker build, remote deployment, model download or real GPU inference ran here. The live catalogue and weights are external.

For the first comparison use the original construction photo and a fixed seed. Hold lighting, building type, theme, paint and sheen constant. Compare the two 2511 bases before judging the finish edits. Look for complete doors, glazing, finished paving, clear access and a restrained facade. Compare each final against its own base and the exact sheet images. Check every selected family, particularly pale solid colours against plaster and shaded wood repeats. Look for edge drift, altered glazing, texture on steps and changed lighting. Reject a poor result even when the API reports completion.

The software can verify which references it submitted. The model can still omit a finish, synthesize a different grain or change structural details. Automatic placement does not guarantee exact texture fidelity or complete coverage. No hidden paid retry loop was added.

