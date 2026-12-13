# ALEX Elevation Studio | R16 audit and R17 video release

13 December 2026 · Review of the full R16 source and the supplied Wan R8 archive · 2026.12.13.v22-r17-github

**Decision — Supervised pilot only.** R16 scores 6.1/10 for engineering readiness. R17 scores 6.7/10 on the same rubric. These are judgement scores, not image accuracy or measured visual quality. No live Qwen or Wan inference was available. The corrected local workflow is suitable for a private GPU pilot. Do not promise exact product placement or deploy unattended for customer approval.

## Scorecard

| Criterion | Weight | R16 | R17 | Evidence |
|---|---:|---:|---:|---|
| Architecture isolation | 15% | 9 | 9 | Same architectural function, prompt module and workflow code. The material and video stages follow design generation. |
| Automatic user flow | 15% | 8 | 8 | R16 restores automatic completion. R17 adds one optional action per finished image. |
| Placement evidence | 25% | 4 | 4.5 | A sky-only edit passed R16. R17 flags an outer-band-only match. Neither proves that a product covers every intended panel. |
| Recovery and integrity | 20% | 5 | 7 | Repeated renders, altered bases and blank frames reproduced. Added guards and rechecks. |
| Deployment | 15% | 6 | 5.5 | R17 adds seven weights and three node repositories. Their combined installation and performance remain unproven. |
| Verification | 10% | 6.5 | 7.5 | More focused integration checks. The wider suite remains red. |
| Weighted total | 100% | 6.10 | 6.65 | Reported to one decimal place, rounded half up. |

An earlier visual rating cannot be used as an R16 or R17 benchmark. The screenshot showing a manual placement grid belongs to the earlier interaction. The R16 browser tests explicitly check that normal creation requires no drawing step.

## Findings reproduced on R16 and retested on R17

The 20 diagnostic scenarios used synthetic photos, fake engine responses, local files and isolated temporary workspaces. They measure behaviour under controlled faults. They do not estimate the real-world frequency of these faults.

| Risk | R16 behaviour | R17 behaviour and source |
|---|---|---|
| High · False material confidence | In each of two synthetic outputs, all 768 changed pixels were in the top third. Zero changed on the façade. All three finishes got colour evidence and the ZIP was ready without warnings. | Both require review. An ungrounded patch restricted to the outer bands is inconclusive. This can also warn on legitimate parapet or plinth work. See studio/finish_review.py. |
| High · Invalid designs | Black and white bases advanced to both material jobs. An isolated screen also accepted a mirror, a 40 px translation and random noise. Only the near-copy was rejected. | All six controls rejected. The black/white workflow stopped after three submissions, before two material jobs. See studio/quality.py. The checks target obvious faults and can miss subtler drift. |
| High · Changed source | Replacing model/design_1.png after acceptance let a magenta substitute reach the next render. Altering the public base could also slip through a direct regeneration call. | Both tests stopped before an extra submission. studio/v22.py verifies saved and model-space base hashes before regeneration. Historical images may still exist. |
| High · Repeat billing | After an injected inference failure the actual retry seed differed from its request fingerprint. A later prepare call raised the graph count from six to seven. | studio/v22.py records the actual sampler seed. The saved candidate verified and the count stayed at six. |
| High · ZIP recovery | Export failure after a successful reapplication made Resume render another revision. Revision 2 became 3. | studio/webapp.py retries packaging alone. The archive returned at revision 2 with six total submissions. |
| High · Bad catalogue file | One broken Solid Colour file caused 32/32 creation failures across four eight-seed groups. A larger catalogue still broke 9/20 wood-only seeds. | Zero failures in both sweeps. studio/storage.py checks image headers, studio/pipeline.py avoids speculative sampling for complete selections. A bad exact choice is rejected. This does not test texture semantics. |
| High · Checkpoint integrity | All six single-byte files were treated as present. Re-enabling SHA-256 left size-only records unchanged. | scripts/download_models.py checks header length and tensor offsets, rejects truncation and upgrades size-only records. SKIP_MODEL_SHA256=1 remains the quick default. Local hashing cannot establish upstream authenticity. |
| Medium · Silent selection errors | A misspelled field submitted two edits. Oak-2 could be shown as Oak’s second preview. | Unknown finish fields now fail with zero submissions. studio/swatch_gallery.py reserves primary names before alternate previews. |
| Medium · No-op state | Removing all sheets yielded identical outputs with no unchanged indicator. A local reset failed when the engine was offline. | Both candidates are marked unchanged. A complete reset to None copied the saved bases offline in the test. |
| Medium · Missing inputs | Deleting the catalogue source correctly blocked reapplication. A stale local reference blocked new export. A missing report required review. | Safeguards retained. A historical ZIP does not restore project state on a new worker. |

## What the video integration changes

The product picker and architecture generation stay separate. The browser sends only a design number and the exact SHA-256 of its completed image. The worker checks both finished options and uses final_option_1.png or final_option_2.png. It verifies a saved copy before rendering and rechecks the source and MP4 before serving. The original finished files and image ZIP survived the end-to-end test without a single changed byte.

The provided Wan graph is unchanged on disk. Runtime settings use two outward clips with a 4+4 step split. The video prompt now asks to preserve existing lighting and avoids assuming daylight or balconies. FFmpeg constructs the returns by reversing frames. A convincing motion score does not establish true camera geometry. There is no automatic redraw, camera reconstruction or guarantee of material fidelity.

- studio/showcase.py and studio/webapp.py handle hash binding, job exclusion, retry and MP4 access. The HTTP launcher's byte-range support is in studio_local.py.
- studio/wan_pod.py, studio/wan_native.py, studio/lightning.py, studio/wan_arc.py and studio/wan_quality.py handle requests, model checks, recovery, encoding and screening.
- Dockerfile installs FFmpeg, WanVideoWrapper, KJNodes and VideoHelperSuite. Image and video manifests and inventories remain separate. No model download occurs on a health probe.
- Video is a browser HTTP feature. Earlier queue, estimator, quotation, scale and legacy CLI workflows remain outside this integration.

## Test ledger

| Check | Result |
|---|---|
| R16 source | 182 manifest entries verified in 183 files. All 202 configured tests and five JavaScript suites passed. |
| R17 configured suite | 218 passed. Includes automatic design isolation, two-stage handoff, failed-video resume, ZIP recovery, default graph assets, mocked node schemas, checksum checks and real FFmpeg tests. |
| Wider repository | R16 had 323 passing and 56 failing tests. R17 had 339 passing and 56 failing. Both had 26 passing subtests. Exact failing identifiers matched. |
| Browser logic | All six JavaScript test files and the reconnect check passed in Node. DOM fixtures and HTTP loopback were used. Visual review in a real browser remains open. |
| Local HTTP | Both startup entrypoints answered health checks. The authenticated launcher test selected Design 2. Invalid input, concurrent submission, repeated click, partial content, stale source and corrupt MP4 cases were exercised. Design 1 failure and retry issued no Qwen work. |
| Video processing | Actual FFmpeg and ffprobe measured H.264, yuv420p, 768 × 480, 381 frames at 24 fps and 15.875 seconds on a simulated moving source. Frozen and same-direction fixtures were rejected. The local encode time is unrelated to GPU inference time. |
| Unverified | Linux Docker build, shell execution, dependency resolution, checkpoint downloads, real GPU memory handoff, motion quality, model latency, billing and a live RunPod deployment. |

The 56 failures comprise 23 estimation, 14 pipeline, 7 scale, 7 older web, 2 direct-material, 1 direct-pipeline, 1 creative-pipeline and 1 quotation/material-choice case. They are retained and recorded in docs/r17-evidence/baseline-failures.txt. The configured suite is a subset. No failed test was deleted to get a green repository-wide result.

## Release decision

The earlier warning near (81%, 33%) identifies the centre of a flagged comparison window. On a 1024 × 768 image this is around (829, 253), near the upper-right roof or balcony edge. Compare the 2511 base and the material result at the same zoom before selecting the video. It is a location, not a drift percentage or proof of structural change. See studio/alignment.py.

For the first GPU pilot, use at least a daylight home, a night or dusk façade, an oblique commercial building, and a tall portrait photo. For each, generate a fresh pair and check every requested sheet, protected opening and visible light against the base. Generate only one video first. Compare the opening, left extreme, midpoint, right extreme and closing frame with the PNG. Record GPU memory, elapsed time, retries and cost. Do not expand the rollout if a result loses sheets, moves openings, changes the time of day or performs unrequested work.

Record validated build revisions before repeating the experiment. The no-volume setup is temporary. Download the images and video before worker replacement. If a secret was ever visible in a URL or screenshot, rotate that secret.

## Reproduction

See R17_GUIDE.md for install and control instructions. Run python -m pytest -q for configured coverage and python -m pytest -q tests for the wider suite. From the source root run python docs/r17-evidence/probe_release.py to repeat the controlled fault checks, or python docs/r17-evidence/default_encode.py to repeat the normal-size simulated encode. The evidence folder contains the baseline and final outcomes. All synthetic test outputs are disposable.

R16 source SHA-256 — 6223919b09027fe0128971909368bb3f92f41c37d915a2023c3611a7518ee3d9

Wan R8 input SHA-256 — 72c0777d085600d8fef92e2cdc8298566ae4042c480f3a038ab16744541cec93
