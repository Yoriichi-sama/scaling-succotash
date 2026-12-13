import datetime
import json
import os
import shutil
import uuid
from pathlib import Path
from PIL import Image, ImageChops
from . import prompts, workflows
from .images import normalize, prepare_building, restore_framing
from .materials import random_product_options, OPTION_SELECTION_STRATEGY
from .settings import resolve_seed, SEED_LIMIT, REFERENCE_PIPELINE, CREATIVE_PIPELINE, DIRECT_PIPELINE, DEFAULT_PIPELINE, V18_PIPELINE
from .quality import compare_images
from .storage import ROOT, atomic_json, digest, load_active_catalog, package_project, product_list, reference_names


class Pipeline:
    def __init__(self, project, backend, retry_failed=False):
        self.project = Path(project)
        self.backend = backend
        self.retry_failed = retry_failed
        self.config = json.loads((self.project / "project.json").read_text())
        self.state = self.project / "state"
        self.state.mkdir(exist_ok=True)

    def execute(self, graph, name, video=False):
        if video:
            raise RuntimeError("Video generation is disabled in this release")
        destination = self.project / name
        state_file = self.state / (Path(name).stem + ".json")
        raw = self.model_image(name) if not video else destination
        raw.parent.mkdir(parents=True, exist_ok=True)
        if self.config.get('image_pipeline') == V18_PIPELINE:
            from .v18 import retry_seed
            graph = retry_seed(self, Path(name).stem, graph, sampler='220' if video else '9' if graph.get('9',{}).get('class_type') in ('KSampler', 'SamplerCustom') else '11')
        self.backend.execute(graph, raw, state_file, video=video, retry_failed=self.retry_failed)
        baseline = None
        mode, stem = self.config.get("image_pipeline"), Path(name).stem
        if not video:
            if mode == CREATIVE_PIPELINE and stem in ("design_1", "design_2"):
                baseline = self.model_image("cleaned.png")
            elif mode == CREATIVE_PIPELINE and stem in ("option_1", "option_2"):
                baseline = self.model_image(stem.replace("option_", "design_") + ".png")
            elif mode == REFERENCE_PIPELINE and stem in ("reference_1", "reference_2"):
                baseline = self.model_image("cleaned.png")
            elif mode == REFERENCE_PIPELINE and stem in ("option_1", "option_2"):
                baseline = self.model_image(stem.replace("option_", "reference_") + ".png")
            elif mode in ("2511-cleanup-qwen21-design", DIRECT_PIPELINE) and stem in ("option_1", "option_2"):
                baseline = self.model_image("cleaned.png")
        if baseline is not None:
            if baseline.is_file():
                with Image.open(raw) as result, Image.open(baseline) as reference:
                    unchanged = result.size == reference.size and ImageChops.difference(
                        result.convert("RGB"), reference.convert("RGB")).getbbox() is None
                if unchanged:
                    state = json.loads(state_file.read_text())
                    if mode == CREATIVE_PIPELINE and stem in ("option_1", "option_2") and self.config.get("optional_material_accents"):
                        # Optional accents can legitimately leave a finished design unchanged.
                        # Record the observation without inventing a reason for the model's choice.
                        state["matches_base_design"] = True
                        atomic_json(state_file, state)
                    else:
                        model = "Qwen Edit 2511" if stem in ("design_1", "design_2") else "Qwen 2.1"
                        error = f"{model} returned an exact copy of {baseline.name}; use --retry-failed to retry this stage"
                        state.update(status="FAILED", error=error)
                        atomic_json(state_file, state)
                        raise RuntimeError(error)
        if raw != destination:
            state = json.loads(state_file.read_text())
            if not destination.is_file() or digest(destination) != state.get("export_sha256"):
                restore_framing(raw, destination, self.config["geometry"])
                state["export_sha256"] = digest(destination)
                atomic_json(state_file, state)
        if (not video and mode in (CREATIVE_PIPELINE, DIRECT_PIPELINE) and stem in ("option_1", "option_2")
                and self.config.get("quality_checks") == "material-change-v1"):
            # Compare public images after identical padding removal. A warning is not a material classifier.
            state = json.loads(state_file.read_text())
            source = self.project / ("cleaned.png" if mode == DIRECT_PIPELINE else stem.replace("option_", "design_") + ".png")
            if source.is_file() and not source.is_symlink():
                key = {"source_sha256": digest(source), "output_sha256": digest(destination)}
                if any(state.get("material_change", {}).get(k) != v for k, v in key.items()):
                    check = compare_images(source, destination)
                    if mode == DIRECT_PIPELINE and check.get("status") == "review_needed":
                        check["warning"] = "Very little changed from the cleaned photo. Review the design or generate 2 new designs."
                    state["material_change"] = {**check, **key}
                    atomic_json(state_file, state)
        return destination

    def model_image(self, name):
        # Keep padded model inputs separate from images exported at the original framing.
        return self.project / "model" / name if self.config.get("geometry") else self.project / name

    def saved_graph(self, name):
        stem = Path(name).stem
        if not (self.state / (stem + ".json")).exists():
            return None
        path = self.state / (stem + "_workflow.json")
        if not path.is_file():
            raise RuntimeError(f"Missing saved workflow for {name}; restore its state folder from backup")
        return json.loads(path.read_text())

    def reuse_saved(self, name, video=False):
        graph = self.saved_graph(name)
        if graph is None:
            return False
        self.execute(graph, name, video)
        return True

    def reuse_cleanup(self):
        if not self.config.get("reused_cleanup"):
            return self.reuse_saved("cleaned.png")
        # A refresh owns independent copies, not the parent's ComfyUI job or paths.
        expected = self.config["reused_cleanup"]
        for path, key in ((self.model_image("cleaned.png"), "sha256"),
                          (self.project / "cleaned.png", "export_sha256")):
            if path.is_symlink() or not path.is_file() or digest(path) != expected[key]:
                raise RuntimeError("Saved cleanup changed. Restore this round's cleaned images before retrying.")
        print("Using the saved cleaned photo for this new design round", flush=True)
        return True

    def verified_option(self, option):
        path = self.project / f"option_{option}.png"
        state_file = self.state / f"option_{option}.json"
        if not path.is_file() or not state_file.is_file():
            return False
        state = json.loads(state_file.read_text())
        checksum = "export_sha256" if self.config.get("geometry") else "sha256"
        if state.get("status") != "COMPLETED" or digest(path) != state.get(checksum):
            return False
        if self.config.get("generation_mode") == "v22-complete-elevation":
            from .material_contract import request_identity, fingerprint
            if state.get("material_request_fingerprint") != fingerprint(request_identity(self.project, self.config, option)):
                return False
        try:
            with Image.open(path) as image:
                image.verify()
        except (OSError, ValueError):
            return False
        return True

    def discard_design(self, option):
        # Compatibility for old callers: original designs are now permanent outputs.
        # Keep exported, model and ComfyUI copies through material/video/resume stages.
        return False

    def prepare_options(self):
        if self.config.get("image_pipeline") == V18_PIPELINE:
            from .v18 import prepare
            return prepare(self)
        if self.config.get("image_pipeline") == DIRECT_PIPELINE:
            return self.prepare_direct_options()
        if self.config.get("image_pipeline") == CREATIVE_PIPELINE:
            return self.prepare_material_options()
        cfg, root = self.config, self.project
        width, height = cfg["working_size"]
        prefix = "studio/" + root.name
        design_first = cfg.get("image_pipeline") == REFERENCE_PIPELINE
        pending = []
        # Resume final jobs first; older projects may have deleted their 2511 designs.
        for option in (1, 2):
            if design_first and self.saved_graph(f"option_{option}.png") is not None:
                if not self.reuse_saved(f"reference_{option}.png"):
                    raise RuntimeError("Missing saved reference-design job; restore the project state folder from backup")
            if self.reuse_saved(f"option_{option}.png"):
                self.discard_design(option)
            else:
                pending.append(option)
        if pending:
            print("Cleaning the central building with Qwen Edit 2511 · 25 steps", flush=True)
            if not self.reuse_cleanup():
                original = self.backend.upload(root / "working.png")
                self.execute(workflows.edit_graph(original, cfg.get("cleanup_prompt", prompts.CLEANUP), cfg["seed"], width, height,
                                                 prefix + "/cleaned", steps=25), "cleaned.png")
            self.backend.release()
            cleaned = self.backend.upload(self.model_image("cleaned.png"))
            if design_first:
                for option in pending:
                    print(f"Creating reference design {option}/2 without catalogue products · Qwen Image 2.1", flush=True)
                    if not self.reuse_saved(f"reference_{option}.png"):
                        prompt = prompts.design_prompt(cfg["building_type"], cfg["theme"], option, cfg.get("subtype"),
                                                       cfg.get("business_name"), cfg.get("palette", "auto"), cfg.get("finish", "matte"))
                        self.execute(workflows.reference_graph(cleaned, prompt, cfg["seed"] + option,
                                                               prefix + f"/reference_{option}", steps=25,
                                                               precision="int8_convrot"), f"reference_{option}.png")
            woods = [self.backend.upload(root / name) for name in reference_names(cfg, "wood")]
            marbles = [self.backend.upload(root / name) for name in reference_names(cfg, "marble")]
            for option in pending:
                if design_first:
                    print(f"Replacing accent materials in reference design {option}/2 with your products · Qwen Image 2.1", flush=True)
                    source = self.backend.upload(self.model_image(f"reference_{option}.png"))
                    prompt = prompts.product_prompt(len(woods), len(marbles))
                else:
                    print(f"Completing saved project's direct design {option}/2 · Qwen Image 2.1", flush=True)
                    source = cleaned
                    prompt = prompts.legacy_direct_prompt(len(woods), len(marbles), cfg.get("business_name"),
                                                         building_type=cfg["building_type"], theme=cfg["theme"], subtype=cfg.get("subtype"),
                                                         palette=cfg.get("palette", "auto"), finish=cfg.get("finish", "matte"), option=option)
                graph = workflows.product_graph(source, woods, marbles, prompt, cfg["seed"] + 100 + option,
                                                prefix + f"/option_{option}", steps=25, precision="int8_convrot")
                self.execute(graph, f"option_{option}.png")
                cfg.setdefault("option_sources", {})[str(option)] = f"reference_{option}" if design_first else "cleaned"
                atomic_json(root / "project.json", cfg)
                self.discard_design(option)  # Only legacy projects can have 2511 design files.
        self.backend.release()
        if cfg.get("status") not in ("GENERATING_VIDEO", "COMPLETED"):
            cfg["status"] = "AWAITING_SELECTION"
            atomic_json(root / "project.json", cfg)

    def prepare_direct_options(self):
        """2511 cleans only. Each 2.1 design independently sees cleanup and its own products."""
        cfg, root = self.config, self.project
        prefix = "studio/" + root.name
        pending = [i for i in (1, 2) if not self.reuse_saved(f"option_{i}.png")]
        if pending:
            if not self.reuse_cleanup():
                print("Cleaning the building · Qwen Edit 2511 · 25 steps", flush=True)
                original = self.backend.upload(root / "working.png")
                self.execute(workflows.edit_graph(original, cfg["cleanup_prompt"], cfg["seed"],
                                                 *cfg["working_size"], prefix + "/cleaned", steps=25), "cleaned.png")
            cleaned = self.backend.upload(self.model_image("cleaned.png"))
            for option in pending:
                print(f"Creating elevation {option}/2 with your materials · Qwen 2.1 BF16 · 60 steps", flush=True)
                woods = [self.backend.upload(root / name) for name in reference_names(cfg, "wood", option)]
                marbles = [self.backend.upload(root / name) for name in reference_names(cfg, "marble", option)]
                graph = workflows.product_graph(cleaned, woods, marbles, cfg["material_prompts"][str(option)],
                                                cfg["seed"] + 100 + option, prefix + f"/option_{option}",
                                                steps=60, precision="bf16", source_denoise=None, cache_device="off")
                self.execute(graph, f"option_{option}.png")
                cfg.setdefault("option_sources", {})[str(option)] = "cleaned"
                atomic_json(root / "project.json", cfg)
        self.backend.release()
        if cfg.get("status") not in ("GENERATING_VIDEO", "COMPLETED"):
            cfg["status"] = "AWAITING_SELECTION"
            atomic_json(root / "project.json", cfg)

    def prepare_material_options(self):
        cfg, root = self.config, self.project
        width, height = cfg["working_size"]
        prefix = "studio/" + root.name
        pending = []
        sampling = cfg.get("sampling", {})
        # Completed finals resume after their verified design intermediates were removed.
        for option in (1, 2):
            if self.reuse_saved(f"option_{option}.png"):
                cfg.setdefault("option_sources", {})[str(option)] = f"design_{option}"
                atomic_json(root / "project.json", cfg)
                self.discard_design(option)
            else:
                pending.append(option)
        if pending:
            if not self.reuse_cleanup():
                print("Cleaning the central building · Qwen Edit 2511 · 25 steps", flush=True)
                original = self.backend.upload(root / "working.png")
                self.execute(workflows.edit_graph(original, cfg.get("cleanup_prompt", prompts.CLEANUP), cfg["seed"], width, height,
                                                 prefix + "/cleaned", steps=25), "cleaned.png")
            cleaned = self.backend.upload(self.model_image("cleaned.png"))
            prompt = cfg.get("design_prompt") or prompts.elevation_prompt(
                cfg["building_type"], cfg["theme"], cfg.get("subtype"),
                cfg.get("business_name"), cfg.get("palette", "auto"), cfg.get("finish", "auto"))
            print("Design prompt:", prompt, flush=True)
            for option in pending:
                if not self.reuse_saved(f"design_{option}.png"):
                    print(f"Designing front elevation {option}/2 · Qwen Edit 2511 · {sampling.get('design_steps', 25)} steps", flush=True)
                    self.execute(workflows.edit_graph(cleaned, prompt, cfg["seed"] + option, width, height,
                                                     prefix + f"/design_{option}", steps=sampling.get("design_steps", 25),
                                                     negative=prompts.DESIGN_NEGATIVE,
                                                     denoise=sampling.get("design_denoise", 1.0)), f"design_{option}.png")
            self.backend.release()  # Unload 2511 before loading the BF16 2.1 weights.
            for option in pending:
                print(f"Applying material combination {option}/2 · Qwen Image 2.1 BF16", flush=True)
                source = self.backend.upload(self.model_image(f"design_{option}.png"))
                woods = [self.backend.upload(root / name) for name in reference_names(cfg, "wood", option)]
                marbles = [self.backend.upload(root / name) for name in reference_names(cfg, "marble", option)]
                material_prompt = cfg.get("material_prompts", {}).get(str(option)) or prompts.material_prompt(len(woods), len(marbles))
                graph = workflows.product_graph(source, woods, marbles, material_prompt,
                                                cfg["seed"] + 100 + option, prefix + f"/option_{option}",
                                                steps=sampling.get("material_steps", 25), precision="bf16",
                                                source_denoise=sampling.get("material_denoise"),
                                                cache_device=sampling.get("material_cache", "auto"))
                self.execute(graph, f"option_{option}.png")
                cfg.setdefault("option_sources", {})[str(option)] = f"design_{option}"
                atomic_json(root / "project.json", cfg)
                self.discard_design(option)
        self.backend.release()
        if cfg.get("status") not in ("GENERATING_VIDEO", "COMPLETED"):
            cfg["status"] = "AWAITING_SELECTION"
            atomic_json(root / "project.json", cfg)

    def make_video(self, option):
        raise RuntimeError("Video generation is disabled in the image-only release")


def create_project(project, source, building_type, theme, wood=None, marble=None, seed=-1, *, subtype=None, business_name=None,
                   palette="auto", finish="auto", image_pipeline=None, selected_skus=None):
    root = Path(project)
    image_pipeline = image_pipeline or DEFAULT_PIPELINE
    if image_pipeline not in (CREATIVE_PIPELINE, DIRECT_PIPELINE, V18_PIPELINE):
        raise ValueError("Unsupported new-project workflow")
    if (root / "project.json").exists():
        raise ValueError("Project directory already exists; use --resume")
    if building_type not in prompts.BUILDING_SUBTYPES:
        raise ValueError("Choose one of the listed building types")
    subtype = subtype or prompts.DEFAULT_SUBTYPES[building_type]
    if business_name is None:
        business_name = ""
    business_name = prompts.normalize_name(business_name)
    prompts.elevation_prompt(building_type, theme, subtype, business_name, palette, finish)  # Validate before creating files.
    resolved_palette, _, _ = prompts.surface_choices(building_type, theme, palette, finish)
    resolved_seed = resolve_seed(seed)
    automatic = wood is None and marble is None
    options = None
    families = ("wood", "marble")
    acps = []
    if image_pipeline == V18_PIPELINE:
        from .direct_materials import PRODUCT_COUNTS, choose_options
        catalog = load_active_catalog(ROOT)
        if not automatic:
            if wood is None or marble is None:
                raise ValueError("Supply both product groups or leave both automatic")
            catalog["wood"] = [wood] if isinstance(wood, dict) else list(wood)
            catalog["marble"] = [marble] if isinstance(marble, dict) else list(marble)
        families = tuple(PRODUCT_COUNTS)
        if os.getenv("STUDIO_GENERATION_MODE", "v22") in ("direct", "v22"):
            # For a complete explicit V22 pair the selected references are
            # bound by v22.configure. Do not decode unrelated random swatches.
            if (automatic and os.getenv("STUDIO_GENERATION_MODE", "v22") == "v22"
                    and isinstance(selected_skus, dict)
                    and (not {"1","2"}.intersection(selected_skus) or {"1","2"} <= set(selected_skus))):
                catalog = {}
            options = choose_options(catalog, resolved_seed, allow_empty=os.getenv("STUDIO_GENERATION_MODE", "v22") == "v22")
            catalog = {kind: list({p["id"]: p for group in options.values() for p in group[kind]}.values())
                       for kind in families}
        wood, marble, acps = (catalog.get(kind, []) for kind in ("wood", "marble", "acp"))
    elif automatic:
        options = random_product_options(load_active_catalog(ROOT), resolved_seed)
        combined = {kind: list({p["id"]: p for group in options.values() for p in group[kind]}.values())
                    for kind in ("wood", "marble")}
        wood, marble = combined["wood"], combined["marble"]
    elif wood is None or marble is None:
        raise ValueError("Supply both product groups or leave both automatic")
    woods = [wood] if isinstance(wood, dict) else list(wood)
    marbles = [marble] if isinstance(marble, dict) else list(marble)
    if image_pipeline != V18_PIPELINE and len(woods) + len(marbles) > 15:
        raise ValueError("Use at most 15 products; the first image input holds the building design")
    config = {"version": 18 if image_pipeline == V18_PIPELINE else 16, "image_pipeline": image_pipeline, "building_type": building_type, "subtype": subtype, "theme": theme,
              "cleanup_prompt": prompts.CLEANUP,
              "sampling": {"design_steps": 40, "design_denoise": 1.0, "material_steps": 40,
                           "material_denoise": None, "material_cache": "off"},
              "quality_checks": "material-change-v1", "optional_material_accents": False,
              "material_policy": "visible-wood-marble-existing-surfaces-no-quota",
              "product_selection": {"mode": "automatic", "strategy": OPTION_SELECTION_STRATEGY} if automatic else {"mode": "provided"},
              "material_options": options or {str(i): {"wood": woods, "marble": marbles} for i in (1, 2)},
              "palette": palette, "resolved_palette": "model chooses" if palette == "auto" else resolved_palette, "finish": finish,
              "facade_balance": prompts.SURFACE_POLICY,
              "business_name": business_name, "wood": woods, "marble": marbles,
              "requested_seed": seed, "seed": resolved_seed, "status": "CREATED", "source_sha256": digest(source)}
    if image_pipeline == V18_PIPELINE:
        config["acp"] = acps
    config["design_prompt"] = prompts.balanced_elevation_prompt(building_type, theme, subtype, business_name, palette, finish)
    if image_pipeline != V18_PIPELINE:
        config["material_prompts"] = {str(i): prompts.balanced_material_prompt(
            len(product_list(config, "wood", i)), len(product_list(config, "marble", i))) for i in (1, 2)}
    if image_pipeline == DIRECT_PIPELINE:
        config.pop("design_prompt")
        config["sampling"] = {"cleanup_steps": 25, "design_steps": 60, "design_model": "qwen21-bf16",
                              "material_cache": "off", "design_denoise": 1.0}
        config["facade_balance"] = "Design from cleanup using paint, plaster, ACP and selective catalogue accents; no coverage quota."
        config["material_prompts"] = {str(i): prompts.direct_design_prompt(
            building_type, theme, len(product_list(config, "wood", i)), len(product_list(config, "marble", i)),
            subtype, business_name, palette, finish) for i in (1, 2)}
    for kind in families:
        products = product_list(config, kind)
        reference_names(config, kind)  # Validate the count before writing files.
        if len({p["id"] for p in products}) != len(products):
            raise ValueError(f"Choose each {kind} product only once")
    root.mkdir(parents=True, exist_ok=True)
    from PIL import ImageOps
    with Image.open(source) as image:
        if image.width * image.height > 40_000_000:
            raise ValueError("Building photo exceeds 40 megapixels")
        ImageOps.exif_transpose(image).convert("RGB").save(root / "original.png")
    config["geometry"] = prepare_building(source, root / "working.png")
    config["working_size"] = config["geometry"]["model_size"]
    for kind in families:
        for name, product in zip(reference_names(config, kind), product_list(config, kind)):
            normalize(ROOT / product["path"], root / name, material=True)
    if selected_skus is not None:
        if not isinstance(selected_skus, dict):
            raise ValueError("selected_skus must be an object")
        config["user_selected_skus"] = selected_skus
    if image_pipeline == V18_PIPELINE:
        from .v18 import configure
        configure(root, config)
    atomic_json(root / "project.json", config)
    return root


def create_design_variation(project, previous, round_number):
    """Keep the previous round; reuse cleanup only when its saved brief is current."""
    root, previous = Path(project), Path(previous)
    old = json.loads((previous / "project.json").read_text())
    checkpoint = previous / "state/cleaned.json"
    clean = json.loads(checkpoint.read_text()) if checkpoint.is_file() else {}
    if not old.get("geometry") or clean.get("status") != "COMPLETED":
        raise ValueError("Finish cleanup first. For older projects without framing data, upload the original as a new project.")
    for path, checksum in ((previous / "model/cleaned.png", "sha256"), (previous / "cleaned.png", "export_sha256")):
        if path.is_symlink() or not path.is_file() or digest(path) != clean.get(checksum):
            raise ValueError("The saved cleaned photo is missing or changed; restore it before refreshing designs.")
    source = previous / "original.png"
    if source.is_symlink() or not source.is_file():
        raise ValueError("The original photo is missing")
    seed = resolve_seed(-1)
    if seed == old["seed"]:
        seed = (seed + 1000) % SEED_LIMIT
    preferences = {key: old[key] for key in ("building_type", "theme")}
    preferences.update({key: old[key] for key in ("subtype", "business_name", "palette", "finish") if key in old})
    selection = old.get("user_selected_skus")
    saved = old.get("direct_material_options", {})
    pin = old.get("generation_mode") == "v22-complete-elevation" and all(k in saved for k in ("1","2"))
    if pin:
        # Fresh composition, same resolved swatches, including Auto and explicit None.
        selection = {}
        for key in ("1", "2"):
            products = {r["family"]:r["id"] for r in saved[key]}
            selection[key] = {f:products.get(f) for f in ("wood","acp","marble")}
    create_project(root, source, seed=seed, selected_skus=selection, **preferences)
    cfg = json.loads((root / "project.json").read_text())
    if pin:
        for key in ("1","2"):
            actual = {r["family"]:(r["id"],r.get("source_sha256")) for r in
                      cfg.get("direct_material_options",{}).get(key,[])}
            for r in saved[key]:
                sku, sha = actual.get(r["family"],(None,None))
                if sku != r["id"] or (r.get("source_sha256") and sha != r["source_sha256"]):
                    raise ValueError(f"Saved {r['family']} swatch changed. Restore it or start a new project.")
    if cfg["geometry"] != old["geometry"]:
        raise ValueError("The original framing differs from the saved cleanup. Start a new project from the original photo.")
    cfg.update(requested_seed=-1, parent_project=previous.name,
               design_family=old.get("design_family", previous.name), design_round=round_number)
    if old.get("cleanup_prompt") != cfg["cleanup_prompt"] or old.get("cleanup_requires_refresh"):
        # An old cleanup can contain rods/props the new brief removes. Start from the original,
        # never edit the already-cleaned image again or modify the previous round.
        cfg["cleanup_refresh_reason"] = "Cleanup instructions changed; cleaning the original photo again."
        atomic_json(root / "project.json", cfg)
        return root
    (root / "model").mkdir(exist_ok=True)
    (root / "state").mkdir(exist_ok=True)
    shutil.copy2(previous / "cleaned.png", root / "cleaned.png")
    shutil.copy2(previous / "model/cleaned.png", root / "model/cleaned.png")
    reused = {key: clean[key] for key in ("sha256", "export_sha256")}
    reused["source_project"] = previous.name
    cfg["reused_cleanup"] = reused
    atomic_json(root / "state/cleaned.json", {**reused, "status": "COMPLETED", "reused": True})
    atomic_json(root / "project.json", cfg)
    return root
