# R14.2 | Comparing a design before and after materials

## What the warning meant

The R14.1 warning displayed the top-left corner of the first square that triggered the check. On the supplied 1024 × 768 Design 1 pair, that square starts at (832, 256) and ends at (959, 383). The old message rounded the origin to 81% and 33%. Those percentages describe a location. The estimated movement there was four pixels to the left.

The right edge of the building and the background both moved slightly. The left edge stayed nearly still. The pattern is consistent with a small scale and framing change during the material pass. This comparison cannot establish damage to the structure, fidelity to the initial construction photo or the precise source of the drift.

| Measurement on supplied WebP pairs | Design 1 | Design 2 |
| --- | --- | --- |
| Flagged preview windows | 6 | 0 |
| Classification | Small framing shift | No shift warning |
| Optional aligned copy | Supported | No correction proposed |

For Design 1 the checker tracked 638 points and held out 160 of them when fitting the transform. Their median disagreement was 2.23 preview pixels before alignment and 0.32 pixels after applying the estimated transform to the coordinates. This tests correspondence on the supplied pair. It does not measure the quality of rendered material or prove every window is aligned. No user photographs are bundled.

## Existing downloads

Use the original design and the matching finished PNG at the same dimensions. Two separate designs cannot validate one another. If the temporary worker is gone, the offline utility only needs these two files and Python with NumPy, Pillow and OpenCV. This check does not launch Runpod.

~~~powershell
python -m pip install numpy Pillow opencv-python-headless
python check_alignment.py design_1.png option_1.png
python check_alignment.py design_1.png option_1.png --out option_1_aligned.png
~~~

The first command with check_alignment.py reports measurements. The second writes a new PNG only when supported and refuses to overwrite an existing path. The same commands can take matching WebP inputs.

## Inside Studio

Save any temporary-worker projects before updating the GitHub deployment. No new environment variables, weights or generation steps are required. Check START_RUNPOD.md for the existing temporary worker setup and R14_1_NOTES.md for the lighting and material controls.

When the checks support a consistent shift, use **Download aligned copy** next to the candidate. Older saved projects reporting a possible local shift can show **Check alignment and download**. This runs the new check against the saved files before permitting a download. The server rechecks the file identities. No client transform is trusted. The generated candidate, project archive and manual panel corrections are separate. Downloads from the alignment button use the original material candidate.

R14.2 checks all flagged preview areas, track consistency across four quadrants, fit error on held-out points and disagreement between the local checks and the global fit. A conflicting local shift or insufficient evidence blocks the aligned download. The preview uses up to 1024 pixels on the longer side. The output keeps the source dimensions. The alignment resamples the image and can soften fine grain. Edge replication is limited to transforms extending at most one preview pixel beyond the image. Inspect window edges, roof railings and texture detail before using the copy. Files over 20 megapixels or 8192 pixels per side are excluded from aligned export.

## Validation scope

Run python -m pytest -q for the configured suite. Run node tests/test_alignment.js for browser action checks. Tests exercise synthetic shifts at two resolutions, local movement, conflicting shifts, unchanged images, stale file hashes, offline downloads, and local requests through the authenticated launcher using a simulated image backend. The wider development suite includes known failures in docs/R12_EXISTING_FAILURES.txt. Live GPU generation, Docker builds and remote deployments were outside this verification.
