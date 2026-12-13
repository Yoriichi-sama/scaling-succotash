# ALEX V22 R14 | Wood, paint and daylight

## Try the new workflow

1. Download existing images before updating a temporary worker. Follow START_RUNPOD.md and keep your existing catalogue. The attached source contains the application, tests and examples. Weights and the complete swatch collection remain external.
2. Start a new design pair to change the wall paint and lighting. For a comparison, use the same original photo, seed, catalogue and material combination. Verify the displayed SKU identifiers too. A seed of -1 randomizes selection. Applying materials to a saved base deliberately preserves its existing paint and illumination.
3. Compare both results at full resolution. Start at the top storey and check each soffit, narrow return, reveal, slat and recessed wall. Look for leftover original timber or a second finish in shade. Check that windows, entry doors, gates, wall paint and the camera view remain stable.
4. For a missed area, open **Fix missed panels** on that candidate. Dashed amber boxes are suggestions. You can correct a panel anywhere, including outside the boxes. Choose the saved finish and mark the top left, top right, bottom right and bottom left of each flat panel. Use rotation for grain direction and Protect for openings. Use separate non-overlapping panels for different planes. The editor accepts up to 64 panels, each with edges and altitudes of at least four pixels.
5. Click **Download corrected copy**. Check the downloaded PNG and keep it separately. The original result, saved material selection and project ZIP stay unchanged. To revise the same copy, keep the editor open and adjust your marked surfaces before downloading again.

## What changed

- Studio selects the actual reference swatches before writing each design prompt. It asks for a separate location for each selected family and avoids suggesting unselected finishes. It compares the wood swatch with palette candidates in CIELAB and requests a distinct painted wall finish. The target and estimated colour distance in project.json describe a plan. They do not measure the generated wall.
- The design brief asks for natural daylight, consistent shadows, skylight in recesses, reflected light on soffits and unlit fixtures. This replaces the previous mix of blue hour and artificial accent lighting.
- The material pass asks for repeated cladding on every storey. If optional vision is enabled, individually validated surface descriptions can supplement the family instruction. With the normal no-vision settings a CPU check looks for warm, directional texture and gives the model coarse positions to inspect. It does not send a segmentation mask or start another model.
- After generation a second scan flags likely unchanged wood-like areas for review. Flat or pale wood, heavy shadow, thin strips, shifted images and relighting can evade this check. Railings, brickwork, matching existing wood and other striped textures can produce false alarms. No boxes is not proof of full coverage. No automatic repaint is triggered.
- The correction tool uses the exact saved normalized reference on marked polygons, with perspective and estimated local shading. Projection may look flat on curved or reflective surfaces. Grain scale is approximate. Stale images, altered swatches, unmapped families and invalid polygons are rejected.

## Local validation and limits

The configured suite passed 158 tests including 11 R14 cases. The broader development suite passed 278 tests with 57 failures. The failing names matched docs/R12_EXISTING_FAILURES.txt. These include older estimate, scale, pipeline and web expectations. They remain unresolved. The configured tests cover the current image workflow.

The synthetic wood test includes separated textured panels, a similar flat paint patch and a changed panel. The loopback correction test checks two simultaneous wood panels, an excluded opening, exact preservation outside the selected pixels, unchanged project files, stale image rejection and modified reference rejection. Simulated generation used five backend graphs for the normal two-design workflow. Local JavaScript checks covered selection, the panel editor, submission, polling and reconnect.

Run python -m pytest -q for the configured suite, python -m pytest -q tests for the wider suite and node tests/test_material_selector.js for the editor checks. The original broad test run was offline and used a simulated image backend. There was no live Runpod deployment, Docker build or GPU render during this review. Real coverage, colour separation and photorealism remain to be judged on your images.
