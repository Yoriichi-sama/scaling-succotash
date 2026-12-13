# ALEX Elevation Studio V22 R12 | Adversarial retest

**Decision** — Suitable for supervised trials. Automatic placement and product fidelity still need blinded GPU evaluation. I would rate the engineering at **7.1/10** using the same weights as the R11 audit. The rating is a judgment about implementation and evidence. It cannot predict the percentage of successful renders.

| Category | Weight | R11 | R12 | Reason for the change |
|---|---:|---:|---:|---|
| Browser integration | 20% | 8 | 8 | Numbered points and earlier map validation. A live browser run is outstanding. |
| Regional geometry | 20% | 8 | 8 | Rejects reversed, misordered and thin quads. Designers still supply the map. |
| Product identity | 20% | 5 | 7 | Pins source bytes, verifies normalized inputs and cross-checks exports against rendering records. |
| Review and delivery | 20% | 5 | 7 | Checks both designs, fails closed on missing evidence and restores prior files on tested write failures. |
| Candidate screening | 10% | 6 | 7 | Detects more local failure patterns. The thresholds are provisional. |
| Deployment evidence | 10% | 4 | 4 | No Docker, A100 or live ComfyUI validation. |

## What broke, what changed, what broke again

1. **Reference integrity.** Six initial failures covered explicit reselection, implicit reuse, resume, a simulated native upload, changed originals and corrupted ZIP references. A valid magenta image replaced the cached wood sample. R12 restored RGB (30, 60, 80) from the original. The reviewer then reproduced a stale project file mislabeling a candidate, an upgrade accepting a changed hashless source and a failed export exposing an older archive. R12 now checks historical requests, binds current rows to the saved render and verifies the archive receipt. The three counterexamples were blocked on retest.
2. **Review and rollback.** A pending review disappeared when the other design was regenerated. The first fix aggregated both records. The reviewer then removed state, replaced output pixels, removed quality records and interrupted backup. R12 checks both published images, binds quality records to option state, reports the same warnings in both export records, and finishes backup copies before removing any current output. Tests inject failure during copy, unlink and project write. A failed regeneration restores the previous candidates and keeps its attempt status separate from the prior review.
3. **Local screening.** Candidate mode originally accepted a red panel, an identical image and a translated patch. Background exposure compensation fixed one false rejection but a reviewer made a no-op look like a change by tinting only the background. The reviewer also got noisy flat fills, cyclic corner order and odd-sized translations through the first checks. R12 now checks both raw and exposure-adjusted differences, local spread, quad direction, edge length and altitude. It pads phase correlation inputs to even dimensions and confirms proposed shifts on overlapping pixels. The reviewer reran all four counterexamples.
4. **Native material output.** The regular Qwen path now samples overlapping regions for suspicious shifts and sudden detail loss. It warns on exposure-only edits of textured inputs. These are review signals. A flagged image remains available for diagnosis. This release does not change model weights, prompt generation, sampling or automatic segmentation.

## Measured results

| Check | R11 | R12 |
|---|---:|---:|
| Configured Python tests passed | 91 | 129 |
| All repository tests passed | 211 | 249 |
| All repository tests failed | 57 | 57 |
| Additional passing subtests | 26 | 26 |

The same 57 test IDs fail in both builds. See R12_EXISTING_FAILURES.txt. The failures include older pipeline, video, estimates, web and scale expectations. The entire repository is still failing. Identical failure IDs do not establish that every behavior is unchanged.

- All 38 new Python cases passed. Existing test files remain in the suite. JavaScript tests used a simulated DOM and covered selectors, coordinate scaling, undo, target binding, clockwise order and minimum panel width.
- A separate reviewer detected 90 of 90 synthetic 10-pixel shifts. The included script also detected all 90, with zero shift alerts on 90 unrelated random texture controls. These checks measure a specific translation detector, not material accuracy.
- The supplied 750 by 563 façade sample produced a byte-identical projection with 14,134 pixels changed and zero changes outside the mapped panels. Its protected polygon does not intersect those panels. A separate synthetic test placed a 60 by 60 protected hole inside a 100 by 100 edit and preserved all 3,600 protected pixels.
- The façade example uses normalized ALW-5054 and a synthetic ACP control. The ZIP has no live catalogue swatches. Provision the real catalogue separately.

## Reproduce from the extracted directory

```sh
python -m pytest -q
python -m pytest tests -q --continue-on-collection-errors
node --check web/app.js
node tests/test_material_selector.js
python scripts/check_r12.py
```

Local environment was Windows, Python 3.11 and OpenCV 5.1.0. Deployment pins OpenCV 4.x. ComfyUI calls in the tests were simulated. Recheck codec and correlation behavior on the deployment build.

## Remaining risks before production

- A valid catalogue entry can itself be mislabeled. Without a trusted prior digest, the first approved source is the starting point for subsequent comparisons. Historical hashes cannot be recovered if the original records never contained them.
- A different authentic texture, small structural edits and repeated patterns can still evade the checks. Legitimate low-detail finishes can trigger review. The offset tolerance is limited to eight RGB levels. Projection quads require at least four pixels of edge length and altitude. Near-diagonal ambiguous orientations may be rejected.
- File-level rollback handles tested exceptions. A process kill, power loss or concurrent writers still require separate recovery testing. Backups and attempt directories consume storage.
- The next release decision should use held-out façades, the same saved base and real swatches, fixed seeds, all seven combinations, human review and separate results for manual and automatic placement. Record wrong-SKU counts, protected changes, no-ops, failures, latency, peak memory and manual effort.
