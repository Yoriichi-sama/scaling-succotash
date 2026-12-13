# ALEX V22 R14.3 | Fresh pairs and missed finishes

## Recover an existing result first

On a temporary worker, download the project ZIP and any corrected copies before changing the deployment. If both references appear on the candidate card, choose **Fix missed panels**. Select **ACP** under Surface and mark four corners of an opaque fascia clockwise from top left. Switch to **Marble** and mark the separate entrance pier. Keep the panels apart and use **Protect** for lamps, glass and openings. Choose **Download corrected copy** to save both changes to one PNG. This does not submit another inference job or overwrite the saved design. The corrected PNG stays separate from the project ZIP. If a material is missing from the references, choose its SKU under material regeneration for that design first. Regeneration can incur GPU charges.

## Install

Merge the update at the root of an R14.2 checkout or start from the full source. Preserve your working catalogue, swatches, secrets and temporary worker settings. No new environment variables or extra models are required. The source omits external checkpoints and your live catalogue assets. Rebuild the GitHub deployment. The footer should show V22 R14.3. A changed code fingerprint can cause older projects to run the material stage again on Resume.

## Check a fresh pair

1. Create a pair using ACP + Marble or Wood + Marble + ACP. Check the exact product IDs on both cards. A fixed seed repeats selection and stage seeds on an unchanged catalogue with the same options. The value -1 randomizes a new submission. Model output may vary.
2. Use **Generate 2 new designs**. The new round reuses compatible cleanup, takes new design seeds, and carries over each option's actual swatches, including resolved Auto choices and explicit omissions. A changed catalogue source for a previously pinned product stops refresh before GPU submission. A separate new upload with -1 may draw different products.
3. Compare the base and candidate on both designs. The design and edit prompts now share targets for the ACP fascia or parapet and the vertical marble entrance pier or adjacent feature wall. Both targets can receive finishes even if they look plain. This deliberately permits changing a previously painted target face. Check surrounding paint, lighting, steps, doors and glazing. Avoid approving a candidate without visually checking the texture, scale and location.
4. The screen compares changed areas to each requested swatch for jobs containing ACP or marble. It rejects uniform tints and ambiguous overlapping colours as evidence. A warning can mean similar colours, small panels or lighting differences. Colour change alone cannot confirm location, coverage, veins or product identity. A review warning leaves the result available. No automatic rerender is triggered.

## Evidence and limits

The stock R14.2 refresh path also called a missing estimate helper. That separate error would stop refresh before rendering. It cannot explain a successfully rendered image with a missing finish. The actual deployed pair, model inputs and selected swatches were unavailable for this incident.

The configured offline Python suite passed 180 tests, including 13 new cases. After updating the version label, 23 prompt, HTTP and fresh-pair tests passed again. All four JavaScript test scripts passed. Two earlier web and queue assertions were updated to require review of the simulated uniform-colour results. Execution and image availability are checked separately. The new cases check the actual submitted image references across rounds, unchanged parent files, stable fixed seeds, missing and substituted assets, swatch-specific colour evidence, a tint-only result and a two-material correction with protected pixels. The default first pair uses five simulated graphs. Refresh uses four more when cleanup is reused.

This is a targeted image-workflow update. The historical full development suite had 57 failures on R14.2 and was not rerun in full for this update. No live Runpod deployment, Docker build or GPU inference was performed. Actual Qwen coverage and visual quality need a fresh production comparison.