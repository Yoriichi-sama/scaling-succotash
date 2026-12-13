**Historical R15 guide. For the current release see [R16_GUIDE.md](R16_GUIDE.md). The drawing step is retired.**

# ALEX Elevation Studio · R15

## Upgrade on GitHub

Download existing projects and corrected PNGs before replacing a temporary worker. Keep the original catalogue, image files and secrets. For R14.3 use the update ZIP at the repository root. It contains the changed files and new directories, without replacing products/catalog.json. For a clean checkout extract the full source. Model weights and the live company swatches are external. Use the included studio_local.py with the rebuilt image. No new environment variables are required. Keep your current HTTP endpoint and temporary data settings. Check the R15 footer.

The first resume after upgrading may submit fresh material work because the generation instructions and cache revision changed. Opening a previously saved project does not itself resubmit inference.

## One ACP collection, three finish families

Store full-size originals as PNG, JPG, JPEG or WebP. The filename without extension becomes the product code for unlisted files. These are example names only.

| Finish | Original for generation | Optional preview | Optional second view |
|---|---|---|---|
| Wood | products/wood/ALW-5050.jpg | products/webp/wood/ALW-5050.webp | products/webp/wood/ALW-5050-2.webp |
| Marble | products/marble/M-101.jpg | products/webp/marble/M-101.webp | products/webp/marble/M-101-2.webp |
| Solid Colour | products/solid/S-01.png | products/webp/solid/S-01.webp | products/webp/solid/S-01-2.webp |

Use lowercase directory names. Keep codes unique within each family. Reserve auto and none for the controls. Avoid a second product code that equals an existing code with -1 or -2 appended. A second view could be a detail or an installation example. Without an original a preview is ignored. The original reference is normalised by Studio before generation. No preview enters that path.

The old products/acp folder and acp data key still mean Solid Colour for compatibility. If that old folder contains mixed finishes, sort its originals into wood, marble and solid first and update any hand-written catalogue paths. Never store the same SKU under both acp and solid. The loader cannot infer a physical product category from a photograph.

Place the products tree in the repository or in the Drive ZIP used by the worker. Explicit family folders are the safest way to import. Unclassified flat files may be skipped. Identical reimports are skipped and conflicting filenames require a unique code. In Studio use **Load catalogue from Drive** to populate an empty or partial catalogue before selecting. This may wake a billed worker and download files. It does not load the image model or submit a photo. Omit that step for a complete built-in catalogue.

## Make previews in one pass

From the project root with the application dependencies installed, run

~~~sh
python scripts/build_previews.py
~~~

You can also use **--root** with a folder containing products. The command only makes missing primary previews. Supplied images remain untouched. When originals change, replace their previews too. Use a new code for a changed product to avoid confusing saved projects. The browser lazily requests thumbnails. When no preview exists the worker makes a WebP up to 360 pixels on its longest side and caches it in memory. Catalogue search matches codes and product names.

## Choose a workflow

1. Upload a building photo and choose the building type, subtype, style, paint and finish.
2. Pick one of the seven combinations. Select **Choose** next to each active finish. Search the swatch library, then click a card. Auto leaves the choice to Studio. Inactive families are excluded. A fixed seed repeats the choices for an unchanged catalogue and configuration.
3. Use the default automatic workflow for concepts. The model assigns finishes to visible opaque faces and is instructed to respect existing openings. It can miss panels or change unassigned areas. Inspect the original, base, final and selected products. A colour change is only a screening signal.
4. For controlled placement select **Place the sheets myself** before creating the pair. Studio generates two base designs and skips the two AI material edits. On the first design, mark at least one four-corner panel for each selected finish. Click top left, top right, bottom right and bottom left. Switch Surface between panels. Rotate the grain if needed. Use Protect for openings and lamps. Editable panels must not overlap. Select **Apply marked sheets**, then repeat for Design 2. The ZIP becomes available after both. Each projection uses the exact saved reference pixels as input, with resampling and estimated shading. Unmarked pixels are preserved relative to that base design. The initial design generation can change the original photograph.
5. The existing **Fix missed panels** action on automatic results creates a standalone PNG. Download it separately. **Generate 2 new designs** retains the resolved swatches and varies the composition. Start a new project to change the selection or placement mode.

## Validation

Run python -m pytest -q for the configured image workflow and python -m pytest -q tests for the broader repository. Run the five tests under tests/ ending in .js with Node. See R15_AUDIT.md for remaining limitations and a real-image acceptance plan.