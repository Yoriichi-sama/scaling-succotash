# ALEX Elevation Studio V22 R16

## Upgrading from R15

1. Save your images and ZIPs before replacing a temporary worker. Back up the original construction photo separately. A replacement worker may start empty. Downloaded image ZIPs cannot restore a worker session.
2. Merge the R15-to-R16 update into your R15 GitHub root. Keep your catalogue, originals, previews and secrets. Use the full source for a clean installation. Model weights and company product files remain external.
3. Build from the updated commit using the root Dockerfile. Keep the existing HTTP endpoint, temporary storage and environment. Use the included studio_local.py on your computer. See [START_RUNPOD.md](START_RUNPOD.md) for authentication.
4. Look for 2026.12.13.v22-r16-github in the worker log. Reload the page and check the V22 R16 footer. The old placement checkbox should be gone.
5. Start a new project from the original building photo or use **Generate 2 new designs** for an available project. Both routes use the R16 architectural brief. Resume keeps any already generated bases, including unfinished R15 bases.

## Using the automatic workflow

Choose the building, theme and lighting settings you normally use. Keep STUDIO_V22_LIGHTING=daylight for daytime or set it to soft-dusk for early evening. The setting belongs to the worker. Pick a finish combination. Leave Auto on or select exact swatches. Click **Create my two designs** once.

The sequence is one cleanup, two independent architectural designs and two automatic finish passes. You do not need to select surfaces. Qwen Edit 2511 sees only the relevant building photo plus the architectural instructions. Qwen 2.1 receives each saved base with the selected sheets. Keep the tab open on a temporary worker. Review and download the images once ready. The expense of two automatic edits replaces the waiting step for former guided users.

- **Before your materials** shows the two saved base designs. The AI can invent a generic texture on a base even though no selected product was provided.
- **With your materials** shows the two Qwen 2.1 results. In the ZIP compare design_option_1.png with final_option_1.png and do the same for Design 2.
- **Generate 2 new designs** retains the resolved products. It uses a new seed and reuses compatible cleanup. It leaves the earlier project available on that worker.
- **Change finishes on the saved designs** is optional. Choose the target first, then change just the desired sheets. Untouched families keep their prior choices. None preserves that part of the base. Selecting None for every family returns the base without a material inference. Changing target resets unsubmitted edits.
- **Resume / retry** on a surviving R15 project waiting for panels applies missing finishes automatically to saved, accepted bases. It can start paid GPU work. If you dislike those bases, generate a fresh pair instead. A missing project after worker replacement requires re-uploading the original.
- Advanced material tests stay collapsed and run only when requested. They are separate GPU experiments.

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

