#!/usr/bin/env python3
"""Run in the GPU Pod terminal. All questions and option selection stay in the CLI."""
import argparse
import datetime
import os
import uuid
from pathlib import Path

from studio.comfy import ComfyClient
from studio.estimates import ensure_reports, auto_settings
from studio.pipeline import Pipeline, create_project
from studio import settings
from studio.preview import Preview
from studio.prompts import THEMES, CAMERA_MOVEMENTS, BUILDING_SUBTYPES, DEFAULT_SUBTYPES, PALETTES, FINISHES, normalize_name
from studio.settings import validate_seed
from studio.storage import gpu_lock, product_list, atomic_json
from studio.workflows import required_classes


def choose(label, choices, default):
    print("\n" + label)
    numbered = not all(key.isdigit() for key in choices)
    aliases = {str(i): key for i, key in enumerate(choices, 1)} if numbered else {}
    for index, (key, text) in enumerate(choices.items(), 1):
        entry = f"{index}: {text} ({key})" if numbered else f"{key}: {text}"
        print("  " + entry + (" [default]" if key == default else ""))
    while True:
        answer = input(f"Choice [{default}]: ").strip().lower() or default
        answer = aliases.get(answer, answer)
        if answer in choices:
            return answer
        print("Choose one of: " + ", ".join(choices))


def ask_design_preferences():
    from studio.prompts_v18 import BUILDING_TYPES
    building_type = choose("Building type", BUILDING_TYPES, "residential")
    subtype = choose("What kind of building?", {key: value[0] for key, value in BUILDING_SUBTYPES[building_type].items()},
                     DEFAULT_SUBTYPES[building_type])
    themes = THEMES[building_type]
    theme = choose("Front elevation theme", {key: value[0] for key, value in themes.items()}, next(iter(themes)))
    palette = choose("Main paint colors", {key: value[0] for key, value in PALETTES.items()}, "auto")
    finish = choose("Surface finish", {key: value[0] for key, value in FINISHES.items()}, "auto")
    print("2511: cleanup at 25 steps, two complete designs at 70 steps. Qwen 2.1: protected product edits at 50 steps each.")
    business_name = ""  # V18 never adds building logos or name text.
    return {"building_type": building_type, "subtype": subtype, "theme": theme, "business_name": business_name,
            "palette": palette, "finish": finish}


def image_path(value):
    while True:
        raw = value or input("Building image path on this Pod: ").strip().strip("\"'")
        path = Path(raw).expanduser().resolve()
        if path.is_file():
            return path
        if value:
            raise ValueError(f"Image not found: {path}")
        print("That file was not found.")


def parse_args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--image")
    p.add_argument("--resume", help="Existing project directory; reuse saved stage results")
    p.add_argument("--retry-failed", action="store_true", help="Explicitly retry stages marked failed/interrupted")
    p.add_argument("--regenerate-materials", action="store_true", help="With --resume, keep cleaned and 2511 designs and rerun Qwen 2.1 materials only")
    p.add_argument("--wood-skus", help="Comma-separated 1 or 2 wood SKU IDs (e.g. W01 or W01,T25_ALX-5003_1)")
    p.add_argument("--acp-skus", help="Comma-separated 1 or 2 ACP SKU IDs (e.g. T25_ALX-08)")
    p.add_argument("--marble-sku", help="Marble SKU ID (e.g. M01)")
    p.add_argument("--serve", help="Serve an existing output folder without starting generation")
    p.add_argument("--no-tunnel", action="store_true", help="Use local preview (forward port 8765 over SSH)")
    p.add_argument("--public-url", default=os.getenv("PREVIEW_PUBLIC_URL"), help="Existing named tunnel HTTPS URL to local preview port")
    p.add_argument("--preview-port", type=int, default=int(os.getenv("PREVIEW_PORT", "8765")))
    p.add_argument("--seed", type=int, default=-1, help="-1 chooses a new random project seed (default); a non-negative seed repeats the setup. Resume keeps the saved seed")
    return p.parse_args()


def main():
    args = parse_args()
    validate_seed(args.seed)
    data_root = Path(os.getenv("DATA_DIR", "/workspace/elevation-data")).resolve()
    preview = None
    try:
        if args.serve:
            project = Path(args.serve).expanduser().resolve()
            if not (project / "project.json").is_file():
                raise ValueError("Not a studio project folder")
            preview = Preview(project, args.preview_port, args.public_url, not args.no_tunnel)
            print("Preview:", preview.start())
            input("Keep this terminal open while sharing. Press Enter to close the links. ")
            return
        backend = ComfyClient(os.getenv("COMFYUI_URL", "http://127.0.0.1:8188"), int(os.getenv("STAGE_TIMEOUT", "7200")), data_root)
        backend.preflight(required_classes() + ["StudioPrecisionLoader", "StudioStageInput", "StudioSamplerInput", "RepeatLatentBatch", "StudioTelemetryImage"])
        with gpu_lock(data_root):
            if args.resume:
                project = Path(args.resume).expanduser().resolve()
                if not (project / "project.json").is_file():
                    raise ValueError("Resume folder has no project.json")
            else:
                source = image_path(args.image)
                preferences = ask_design_preferences()
                project = data_root / "projects" / (datetime.datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
                cli_skus = None
                if args.wood_skus or args.acp_skus or args.marble_sku:
                    cli_skus = {
                        "wood": [x.strip() for x in (args.wood_skus or "").split(",") if x.strip()],
                        "acp": [x.strip() for x in (args.acp_skus or "").split(",") if x.strip()],
                        "marble": [x.strip() for x in (args.marble_sku or "").split(",") if x.strip()],
                    }
                create_project(project, source, seed=args.seed, selected_skus=cli_skus, **preferences)
                atomic_json(project / "estimate_settings.json", auto_settings())
            if preview is None:
                preview = Preview(project, args.preview_port, args.public_url, not args.no_tunnel)
                url = preview.start()
            print("\nProject:", project)
            print("Preview:", url, flush=True)
            pipeline = Pipeline(project, backend, args.retry_failed)
            if args.resume:
                print("Resume keeps saved images and prompts. To use the new design workflow, start a new project with --image ORIGINAL_PHOTO.", flush=True)
            print("Saved project seed:", pipeline.config["seed"], flush=True)
            automatic = pipeline.config.get("product_selection", {}).get("mode") == "automatic"
            print("Automatically selected materials:" if automatic else "Saved project materials:", flush=True)
            for option in ((1, 2) if pipeline.config.get("material_options") else (None,)):
                if option is not None:
                    print(f"  Option {option}:", flush=True)
                if str(option) in pipeline.config.get("direct_material_options", {}):
                    for row in pipeline.config["direct_material_options"][str(option)]:
                        print(f"    {row.get('role', row['family'])}: {row['id']} ({row['name']})", flush=True)
                    continue
                for kind in ("wood", "marble"):
                    print(f"    {kind.capitalize()}: " + ", ".join(f"{p['id']} ({p['name']})" for p in product_list(pipeline.config, kind, option)), flush=True)
            print("Product catalogue:", url + "catalog", flush=True)
            if args.regenerate_materials:
                if not args.resume:
                    raise ValueError("Use --regenerate-materials together with --resume PROJECT_FOLDER")
                from studio.v22 import regenerate_materials
                cli_skus = None
                if args.wood_skus or args.acp_skus or args.marble_sku:
                    cli_skus = {fam: [x.strip() for x in raw.split(",") if x.strip()]
                                for fam, raw in (("wood", args.wood_skus), ("acp", args.acp_skus),
                                                 ("marble", args.marble_sku)) if raw is not None}
                regenerate_materials(pipeline, selected_skus=cli_skus)
            pipeline.prepare_options()
            from studio.webapp import package_images
            archive = package_images(project)
            print("\nOutput folder:", project)
            print("Output ZIP:", archive)
            print("Share/download:", url)
            input("Keep this terminal open while sharing. Press Enter to close the temporary links. ")
    finally:
        if preview:
            preview.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped. Saved progress is retained; use --resume with the project folder.")
    except Exception as exc:
        raise SystemExit(f"Error: {exc}\nSaved projects are under DATA_DIR/projects. Use --resume after resolving the issue.")
