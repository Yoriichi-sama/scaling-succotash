"""Automated tests for Alex Facade V22 (single-pass 50-step Qwen 2.1 material application)."""
import json
import os
import unittest
import zipfile
from unittest.mock import patch

from studio import prompts, prompts_v18, v22
from studio.pipeline import Pipeline, create_project
from studio.quality import generation_details
from studio.storage import digest
from studio.webapp import StudioManager, package_images
from fixtures_v18 import V18Fixture


class V22Tests(V18Fixture):
    def setUp(self):
        super().setUp()
        self.catalog["acp"] = []
        for i in range(4):
            name = f"acp_{i}.png"
            (self.root / name).write_bytes((self.root / f"wood_{i % 3}.png").read_bytes())
            self.catalog["acp"].append({"id": name, "name": f"ACP Panel {i}", "path": name})
        (self.root / "products/catalog.json").write_text(json.dumps(self.catalog))
        with patch.dict(os.environ, {"STUDIO_GENERATION_MODE": "v22", "QWEN2511_DESIGN_STEPS": "70", "QWEN21_MATERIAL_STEPS": "50"}):
            self.project = create_project(
                self.root / "projects/v22_villa",
                self.root / "building.png",
                "residential",
                "modern",
                subtype="villa",
                palette="warm-neutral",
                finish="matte",
                seed=77,
            )
        self.pipeline = Pipeline(self.project, self.backend)

    def test_v22_prompts_and_dynamic_mapping(self):
        self.assertIn("Clean the construction site", prompts.V22_CLEANUP)
        cfg = self.pipeline.config
        self.assertEqual(cfg["version"], 22)
        self.assertEqual(cfg["generation_mode"], v22.MODE)
        self.assertEqual(cfg["sampling"]["material_steps"], 50)
        self.assertIn("Modern architectural building", cfg["design_prompts"]["1"])
        self.assertNotEqual(cfg["design_prompts"]["1"], cfg["design_prompts"]["2"])

        comm_cfg = {**cfg, "building_type": "commercial", "subtype": "general-shop", "theme": "retail"}
        comm_prompt = prompts_v18.v22_design_prompt(comm_cfg, 1)
        self.assertIn("Never force a residential villa entrance onto a commercial shop", comm_prompt)

        assignments = [
            {"role": "primary wood", "product_id": "W1", "product_name": "Teak", "architectural_location": "entrance soffit"},
            {"role": "primary acp", "product_id": "A1", "product_name": "Bronze ACP", "architectural_location": "upper fascia"},
            {"role": "marble accent", "product_id": "M1", "product_name": "Travertine", "architectural_location": "entrance pier"},
        ]
        mat_prompt = prompts_v18.v22_single_pass_material_prompt(assignments)
        self.assertIn("<image1>", mat_prompt)
        self.assertIn("<image2>", mat_prompt)
        self.assertIn("<image3>", mat_prompt)
        self.assertIn("<image4>", mat_prompt)
        self.assertNotIn("<image5>", mat_prompt)

    def test_v22_single_pass_50_steps_and_no_sam(self):
        with patch("studio.v18.invoke", side_effect=AssertionError("SAM must not be called")):
            self.pipeline.prepare_options()

        graphs = self.backend.session.graphs
        # 1 cleanup + 2 independent 2511 designs + 2 single-pass 50-step Qwen 2.1 material runs = 5 graphs
        self.assertEqual(len(graphs), 5)

        # Cleanup (25 steps, BF16)
        self.assertEqual(graphs[0]["11"]["inputs"]["steps"], 25)
        self.assertEqual(graphs[0]["1"]["inputs"]["precision"], "bf16")

        # Design 1 & Design 2 (70 steps, BF16, independent seeds, both from cleaned.png)
        self.assertEqual(graphs[1]["11"]["inputs"]["steps"], 70)
        self.assertEqual(graphs[2]["11"]["inputs"]["steps"], 70)
        self.assertNotEqual(graphs[1]["11"]["inputs"]["seed"], graphs[2]["11"]["inputs"]["seed"])
        cleaned_upload = "studio_" + digest(self.pipeline.model_image("cleaned.png")) + ".png"
        self.assertEqual(graphs[1]["4"]["inputs"]["image"], cleaned_upload)
        self.assertEqual(graphs[2]["4"]["inputs"]["image"], cleaned_upload)

        # Single-pass Qwen 2.1 BF16 (50 steps, CFG 1.0, Euler, Simple, Denoise 1.0)
        for option, g in enumerate(graphs[3:], 1):
            self.assertEqual(g["1"]["inputs"]["unet_name"], "qwen_image_2.1_bf16.safetensors")
            self.assertEqual(g["9"]["inputs"]["steps"], 50)
            self.assertEqual(g["9"]["inputs"]["cfg"], 1.0)
            self.assertEqual(g["9"]["inputs"]["sampler_name"], "euler")
            self.assertEqual(g["9"]["inputs"]["scheduler"], "simple")
            self.assertEqual(g["9"]["inputs"]["denoise"], 1.0)
            design_upload = "studio_" + digest(self.pipeline.model_image(f"design_{option}.png")) + ".png"
            self.assertEqual(g[g["7"]["inputs"]["images.image_1"][0]]["inputs"]["image"], design_upload)
            rows = self.pipeline.config["direct_material_options"][str(option)]
            for idx, row in enumerate(rows, 2):
                node_id = g["7"]["inputs"][f"images.image_{idx}"][0]
                self.assertEqual(g[node_id]["inputs"]["image"], "studio_" + digest(self.project / row["reference"]) + ".png")
                self.assertIn(f"<image{idx}>", g["7"]["inputs"]["prompt"])
                self.assertNotIn(row["id"], g["7"]["inputs"]["prompt"])

        for name in ("original.png", "cleaned.png", "design_1.png", "design_2.png", "option_1.png", "option_2.png",
                     "material_placement_1.json", "material_inputs_1.json", "quality_option_1.json"):
            self.assertTrue((self.project / name).is_file(), f"Missing {name}")
        self.assertNotIn("video_pipeline", self.pipeline.config)

        details = generation_details(self.project)
        self.assertEqual(len(details["stages"]["option_1"]["reference_order"]), 4)

    def test_r4_all_refs_reach_graph_even_when_vision_reports_absent(self):
        def absent(*args):
            return {fam: {"present": False, "confidence": .95, "surfaces": []}
                    for fam in ("wood", "acp", "marble")}
        def freeze(root, cfg, options):
            return {opt: v22.build_material_placement_plan(root, cfg, opt,
                    base_image_path=root / f"design_{opt}.png", vision_analyze_fn=absent)
                    for opt in options}
        with patch("studio.v22._freeze_material_plans", side_effect=freeze), patch.dict(os.environ, {"STUDIO_V22_ABSENT_MATERIAL_POLICY": "skip"}):
            self.pipeline.prepare_options()
        for opt in (1, 2):
            data = json.loads((self.project / f"material_inputs_{opt}.json").read_text())
            refs = data["uploaded_references"]
            self.assertEqual(len(refs), 4)
            self.assertEqual({r["family"] for r in refs[1:]}, {"wood", "acp", "marble"})
            self.assertTrue(all(r["recognition_status"] == "absent" for r in refs[1:]))
            manifest = json.loads((self.project / data["attempt_directory"] / "inputs.json").read_text())
            self.assertEqual(manifest["status"], "generation_completed")
            graph = self.backend.session.graphs[2 + opt]
            for idx, ref in enumerate(refs, 1):
                node = graph["7"]["inputs"][f"images.image_{idx}"][0]
                self.assertEqual(graph[node]["inputs"]["image"], ref["upload_name"])
            self.assertEqual(data["verified_skus"], [])

    def test_r4_single_and_combined_benchmark(self):
        from scripts.material_benchmark import run_benchmark
        self.pipeline.prepare_options()
        before = digest(self.project / "option_1.png")
        summary = run_benchmark(self.project, 1, dims=[768], crop_modes=["full"],
            cfgs=[3.0], orders=["wood,acp,marble"], source_denoises=[None],
            fixed_seed=777, backend=self.backend, catalog_root=self.root,
            family_cases=["wood", "acp", "marble", "all"])
        self.assertEqual(summary["cases_count"], 4)
        self.assertEqual([len(r["uploaded_references"]) for r in summary["results"]], [1,1,1,3])
        self.assertTrue(all(r["parameters"]["seed"] == 777 for r in summary["results"]))
        self.assertEqual(digest(self.project / "option_1.png"), before)

    def test_unchanged_output_retained_with_warning(self):
        self.backend.session.copy_input_ids.add("4")
        self.pipeline.prepare_options()
        self.assertTrue((self.project / "option_1.png").exists())
        qc = json.loads((self.project / "quality_option_1.json").read_text())
        self.assertEqual(qc["review_status"], "REVIEW_REQUIRED")

    def test_regenerate_materials_only_preserves_designs_and_restores_on_failure(self):
        self.pipeline.prepare_options()
        orig_hash = digest(self.project / "original.png")
        clean_hash = digest(self.project / "cleaned.png")
        d1_hash = digest(self.project / "design_1.png")
        d2_hash = digest(self.project / "design_2.png")
        old_opt1_hash = digest(self.project / "option_1.png")

        (self.project / "materials_1.json").write_text("{}")
        (self.project / "showcase_combined.mp4").write_bytes(b"mp4")

        v22.regenerate_materials(self.pipeline)
        self.assertEqual(len(self.backend.session.graphs), 7)  # 5 initial + 2 material passes only
        self.assertEqual(digest(self.project / "original.png"), orig_hash)
        self.assertEqual(digest(self.project / "cleaned.png"), clean_hash)
        self.assertEqual(digest(self.project / "design_1.png"), d1_hash)
        self.assertEqual(digest(self.project / "design_2.png"), d2_hash)
        self.assertNotEqual(digest(self.project / "option_1.png"), old_opt1_hash)
        self.assertEqual(self.pipeline.config["material_revision"], 2)
        self.assertTrue(self.pipeline.config["stale_downstream"]["video"])
        self.assertTrue(self.pipeline.config["stale_downstream"]["reports"])

        # If a subsequent regeneration fails, previous verified option_1.png is restored
        rev2_hash = digest(self.project / "option_1.png")
        self.backend.session.fail_ids.add("8")
        with self.assertRaises(RuntimeError):
            v22.regenerate_materials(self.pipeline)
        self.assertEqual(digest(self.project / "option_1.png"), rev2_hash)

    def test_web_manager_snapshot_and_regenerate_materials_api(self):
        self.pipeline.prepare_options()
        manager = StudioManager(self.root, backend_factory=lambda: self.backend)
        snap = manager.snapshot(self.project.name)
        self.assertTrue(snap["can_regenerate_materials"])
        # The simulated backend returns a uniform tint with no distinct panels.
        self.assertTrue(snap["images_ready"])
        self.assertEqual(snap["material_status"], "review_required")
        self.assertIn("solid colour", snap["material_warnings"]["1"])
        self.assertIn("marble", snap["material_warnings"]["2"])
        self.assertEqual(snap["material_revision"], 1)
        self.assertEqual([s["key"] for s in snap["stages"][:5]], ["cleaned", "design_1", "design_2", "option_1", "option_2"])

        manager.regenerate_materials(self.project.name, {})
        manager.worker.join(10)
        snap2 = manager.snapshot(self.project.name)
        self.assertEqual(snap2["status"], "complete")
        self.assertEqual(snap2["material_revision"], 2)
        with zipfile.ZipFile(package_images(self.project)) as z:
            info = json.loads(z.read(f"{self.project.name}/project_information.json"))
            self.assertEqual(info["version"], 22)


    def test_image_only_queue_rejects_video_and_quotation(self):
        import serverless_handler
        for action in ("video", "quotation", "report"):
            with self.assertRaisesRegex(ValueError, "Image-only"):
                serverless_handler.handler({"input": {"action": action}})

    def test_serverless_handler_end_to_end(self):
        import base64
        from unittest.mock import patch
        import serverless_handler

        b64_img = base64.b64encode((self.root / "building.png").read_bytes()).decode("ascii")
        with patch.object(serverless_handler, "ensure_models_and_comfy", return_value=self.backend), \
             patch.object(serverless_handler, "resolve_data_dir", return_value=self.root), \
             patch.dict(os.environ, {"STUDIO_GENERATION_MODE": "v22", "MATERIAL_REPORTS": "0"}):
            res = serverless_handler.handler({
                "input": {
                    "action": "generate",
                    "image": b64_img,
                    "preferences": {"building_type": "residential", "subtype": "villa", "theme": "modern"},
                }
            })
            self.assertEqual(res["version"], 22)
            # Completed execution must not certify a synthetic flat-colour result.
            self.assertEqual(res["material_status"], "review_required")
            self.assertIn("option_1.png", res["files"])
            self.assertIn("option_2.png", res["files"])


    def test_custom_one_wood_one_acp_one_marble_selection(self):
        with patch.dict(os.environ, {"STUDIO_GENERATION_MODE": "v22", "QWEN2511_DESIGN_STEPS": "70", "QWEN21_MATERIAL_STEPS": "50"}):
            proj = create_project(
                self.root / "projects/v22_custom_3sku",
                self.root / "building.png",
                "residential",
                "modern",
                subtype="villa",
                selected_skus={
                    "primary_wood": "wood_0.png",
                    "secondary_wood": None,
                    "primary_acp": "acp_1.png",
                    "secondary_acp": None,
                    "marble": "marble_1.png",
                },
                seed=88,
            )
        pipe = Pipeline(proj, self.backend)
        pipe.prepare_options()
        graphs = self.backend.session.graphs
        # Option 1 material graph is graphs[3]
        g1 = graphs[3]
        # Exactly 4 LoadImage nodes: <image1> design + <image2> wood_0 + <image3> acp_1 + <image4> marble_1
        load_nodes = [n for n in g1.values() if n["class_type"] == "LoadImage"]
        self.assertEqual(len(load_nodes), 4)
        self.assertIn("images.image_1", g1["7"]["inputs"])
        self.assertIn("images.image_2", g1["7"]["inputs"])
        self.assertIn("images.image_3", g1["7"]["inputs"])
        self.assertIn("images.image_4", g1["7"]["inputs"])
        self.assertNotIn("images.image_5", g1["7"]["inputs"])
        prompt = g1["7"]["inputs"]["prompt"]
        self.assertNotIn("wood_0.png", prompt)
        self.assertNotIn("acp_1.png", prompt)
        self.assertNotIn("marble_1.png", prompt)
        self.assertNotIn("<image5>", prompt)

        # Regenerate materials on Option 1 only with a different wood SKU (wood_2.png)
        v22.regenerate_materials(pipe, option=1, selected_skus={
            "primary_wood": "wood_2.png",
            "primary_acp": "acp_0.png",
            "marble": "marble_0.png",
        })
        g_regen = self.backend.session.graphs[-1]
        self.assertIn("<image2>", g_regen["7"]["inputs"]["prompt"])
        self.assertIn("<image3>", g_regen["7"]["inputs"]["prompt"])
        self.assertIn("<image4>", g_regen["7"]["inputs"]["prompt"])


    def test_single_material_with_others_set_to_none(self):
        with patch.dict(os.environ, {"STUDIO_GENERATION_MODE": "v22", "QWEN2511_DESIGN_STEPS": "70", "QWEN21_MATERIAL_STEPS": "50"}):
            proj = create_project(
                self.root / "projects/v22_wood_only",
                self.root / "building.png",
                "residential",
                "modern",
                subtype="villa",
                selected_skus={
                    "primary_wood": "wood_0.png",
                    "primary_acp": None,
                    "marble": None,
                },
                seed=99,
            )
        pipe = Pipeline(proj, self.backend)
        pipe.prepare_options()
        g1 = self.backend.session.graphs[3]
        # Only 2 LoadImage nodes: <image1> base design + <image2> wood_0.png
        load_nodes = [n for n in g1.values() if n["class_type"] == "LoadImage"]
        self.assertEqual(len(load_nodes), 2)
        self.assertIn("images.image_1", g1["7"]["inputs"])
        self.assertIn("images.image_2", g1["7"]["inputs"])
        self.assertNotIn("images.image_3", g1["7"]["inputs"])
        self.assertIn("existing decorative wood cladding", g1["7"]["inputs"]["prompt"])
        self.assertNotIn("<image3>", g1["7"]["inputs"]["prompt"])
        self.assertNotIn("aluminum composite", g1["7"]["inputs"]["prompt"])
        self.assertNotIn("marble", g1["7"]["inputs"]["prompt"])

    def test_serverless_inner_http_server_and_ping_healthcheck(self):
        from http.server import ThreadingHTTPServer
        import requests
        from studio.webapp import StudioManager, make_handler

        mgr = StudioManager(self.root, backend_factory=lambda: self.backend)
        mgr.serverless_ready = False
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(mgr, ""))
        import threading
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base_url = f"http://127.0.0.1:{srv.server_port}"
            # While warming up, /ping returns 204
            r204 = requests.get(f"{base_url}/ping")
            self.assertEqual(r204.status_code, 204)
            # Once warm, /ping returns 200
            mgr.serverless_ready = True
            r200 = requests.get(f"{base_url}/ping")
            self.assertEqual(r200.status_code, 200)
            # Root / serves index.html without needing a random token
            r_index = requests.get(f"{base_url}/")
            self.assertEqual(r_index.status_code, 200)
            self.assertIn("ALEX", r_index.text)
            # API works at /api/schema
            r_schema = requests.get(f"{base_url}/api/schema")
            self.assertEqual(r_schema.status_code, 200)
            self.assertIn("catalog", r_schema.json())
        finally:
            srv.shutdown()
            srv.server_close()



    def test_extract_products_zip_from_gdrive_archive(self):
        import zipfile
        from scripts.download_products import extract_products_zip

        sample_zip = self.root / "sample_products.zip"
        with zipfile.ZipFile(sample_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("products/wood/NEW_WOOD_99.jpg", (self.root / "wood_0.png").read_bytes())
            z.writestr("products/acp/NEW_ACP_88.jpg", (self.root / "acp_0.png").read_bytes())
            z.writestr("products/marble/NEW_MARBLE_77.jpg", (self.root / "marble_0.png").read_bytes())
        extracted = extract_products_zip(sample_zip, self.root)
        self.assertEqual(extracted, 3)
        cat = json.loads((self.root / "products/catalog.json").read_text())
        self.assertIn("NEW_WOOD_99", [r["id"] for r in cat["wood"]])
        self.assertIn("NEW_ACP_88", [r["id"] for r in cat["acp"]])
        self.assertIn("NEW_MARBLE_77", [r["id"] for r in cat["marble"]])


def test_issue1_vision_grounded_locations(tmp_path):
    from studio.v22 import build_material_placement_plan

    base_img = tmp_path / "design_1.png"
    base_img.write_bytes(b"fake-png")
    ref_img = tmp_path / "wood_ok.png"
    ref_img.write_bytes(b"fake-png")

    cfg = {
        "building_type": "residential",
        "direct_material_options": {
            "1": [
                {"id": "W1", "name": "Oak", "family": "wood", "role": "primary wood", "reference": "wood_ok.png"}
            ]
        },
    }

    def fake_vision(path, prompt):
        assert path == base_img
        return {
            "primary wood": "second-floor balcony soffit only",
            "exclude": ["main_gate", "boundary_wall"],
        }

    plan = build_material_placement_plan(tmp_path, cfg, 1, base_image_path=base_img, vision_analyze_fn=fake_vision)
    assert plan["assignments"][0]["architectural_location"] == "second-floor balcony soffit only"
    assert "main_gate" in plan["protected_regions"]
    assert plan["segmentation_method"] == "vision-grounded-no-sam"


def test_issue2_missing_reference_does_not_lock_family(tmp_path):
    from studio.v22 import build_material_placement_plan

    valid_ref = tmp_path / "wood_ok.png"
    valid_ref.write_bytes(b"fake-png")

    cfg = {
        "building_type": "residential",
        "direct_material_options": {
            "1": [
                {"id": "W1", "name": "Missing Oak", "family": "wood", "role": "primary wood", "reference": "missing.png"},
                {"id": "W2", "name": "Valid Teak", "family": "wood", "role": "primary wood", "reference": "wood_ok.png"},
            ]
        },
    }

    plan = build_material_placement_plan(tmp_path, cfg, 1)
    assert len(plan["assignments"]) == 1
    assert plan["assignments"][0]["product_id"] == "W2"
    assert len(plan["unassigned"]) == 1
    assert plan["unassigned"][0]["product_id"] == "W1"


def test_issue3_material_reference_max_dim_capped(tmp_path, monkeypatch):
    from PIL import Image
    from studio.images import normalize

    src = tmp_path / "swatch.png"
    dst = tmp_path / "swatch_norm.png"
    Image.new("RGB", (2048, 2048), (120, 80, 40)).save(src)

    monkeypatch.delenv("STUDIO_MATERIAL_REF_MAX_DIM", raising=False)
    size = normalize(src, dst, material=True)
    assert max(size) == 768


def test_issue4_content_addressed_reference_cache(tmp_path):
    from studio.images import reference_cache_key

    k_512 = reference_cache_key("abc123", max_side=512)
    k_768 = reference_cache_key("abc123", max_side=768)
    k_1536 = reference_cache_key("abc123", max_side=1536)
    k_other = reference_cache_key("def456", max_side=768)

    assert len({k_512, k_768, k_1536, k_other}) == 4
    assert k_768 == reference_cache_key("abc123", max_side=768)


def test_issue5_record_preserves_comfy_execution_state(tmp_path):
    from types import SimpleNamespace
    from studio.storage import atomic_json, digest
    from studio.v18 import record

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    exported = tmp_path / "option_1.png"
    exported.write_bytes(b"exported-image-bytes")

    atomic_json(
        state_dir / "option_1.json",
        {
            "status": "COMPLETED",
            "fingerprint": "fp-xyz",
            "prompt_id": "comfy-job-123",
            "sha256": "raw-image-hash",
            "invocation_seconds": 12.5,
        },
    )

    p = SimpleNamespace(state=state_dir)
    record(p, "option_1", exported, material_revision=2, review_status="PASSED")

    saved = json.loads((state_dir / "option_1.json").read_text(encoding="utf-8"))
    assert saved["fingerprint"] == "fp-xyz"
    assert saved["prompt_id"] == "comfy-job-123"
    assert saved["sha256"] == "raw-image-hash"
    assert saved["export_sha256"] == digest(exported)
    assert saved["execution"]["fingerprint"] == "fp-xyz"
    assert saved["execution"]["prompt_id"] == "comfy-job-123"
    assert saved["artifacts"]["raw_sha256"] == "raw-image-hash"
    assert saved["artifacts"]["export_sha256"] == digest(exported)
    assert saved["quality"]["status"] == "PASSED"
    assert saved["business"]["material_revision"] == 2


def test_issue6_mutually_exclusive_material_actions():
    from studio.prompts_v18 import MaterialAction, v22_single_pass_material_prompt

    assignments = [
        {"role": "primary wood", "family": "wood", "product_id": "W1", "product_name": "Oak", "architectural_location": "entrance soffit"}
    ]
    prompt_paint = v22_single_pass_material_prompt(assignments, unselected_action=MaterialAction.CONVERT_TO_PAINT)
    assert "Replace only" in prompt_paint
    assert "Use matching exterior paint" in prompt_paint
    assert "or into the selected material" not in prompt_paint
    assert "Use matching exterior paint on existing solid colour" in prompt_paint

    prompt_preserve = v22_single_pass_material_prompt(assignments, unselected_action=MaterialAction.PRESERVE)
    assert "Keep all other surfaces" in prompt_preserve
    assert "Use matching exterior paint" not in prompt_preserve


def test_issue7_and_8_source_latent_and_cfg_negative():
    from studio.workflows import v22_material_pass_graph
    from studio.prompts_v18 import V22_MATERIAL_NEGATIVE

    g_native = v22_material_pass_graph("d.png", ["w.png"], "prompt", 42, "p", steps=50)
    assert g_native["9"]["inputs"]["cfg"] == 1.0
    assert g_native["9"]["inputs"]["denoise"] == 1.0
    assert "source_latent" not in g_native

    g_src = v22_material_pass_graph(
        "d.png", ["w.png"], "prompt", 42, "p", steps=50,
        cfg=2.5, negative_prompt=V22_MATERIAL_NEGATIVE,
        use_source_latent=True, source_denoise=0.85,
    )
    assert "source_latent" in g_src
    assert g_src["9"]["inputs"]["denoise"] == 0.85
    assert g_src["9"]["inputs"]["cfg"] == 2.5
    assert g_src["7"]["inputs"]["negative_prompt"] == V22_MATERIAL_NEGATIVE


def test_issue9_vae_roundtrip_graph():
    from studio.workflows import vae_roundtrip_graph

    g = vae_roundtrip_graph("swatch.png", "studio/vae/test")
    classes = {n["class_type"] for n in g.values()}
    assert classes == {"VAELoader", "LoadImage", "VAEEncode", "VAEDecode", "SaveImage"}


def test_issue10_restore_protected_regions(tmp_path):
    import numpy as np
    from PIL import Image
    from studio.localization import restore_protected_regions

    base_p = tmp_path / "base.png"
    gen_p = tmp_path / "gen.png"
    out_p = tmp_path / "out.png"
    Image.new("RGB", (100, 100), (10, 20, 30)).save(base_p)
    Image.new("RGB", (100, 100), (200, 150, 100)).save(gen_p)

    res = restore_protected_regions(base_p, gen_p, out_p, protected_boxes=[[200, 200, 800, 800]], feather_px=0)
    assert res["enforced"] is True
    assert res["protected_pixels_restored"] == 3600
    arr = np.asarray(Image.open(out_p))
    assert tuple(arr[50, 50]) == (10, 20, 30)
    assert tuple(arr[5, 5]) == (200, 150, 100)


def test_issue18_swatch_crop_modes_and_cache_keys(tmp_path, monkeypatch):
    from PIL import Image
    from studio.images import normalize, reference_cache_key

    src = tmp_path / "sheet.png"
    Image.new("RGB", (1024, 2048), (90, 60, 30)).save(src)

    k_full = reference_cache_key("h1", max_side=512, crop_mode="full")
    k_trim = reference_cache_key("h1", max_side=512, crop_mode="margin_trim", trim_pct=8.0)
    k_sq = reference_cache_key("h1", max_side=512, crop_mode="center_square")
    assert len({k_full, k_trim, k_sq}) == 3

    monkeypatch.setenv("STUDIO_MATERIAL_REF_MAX_DIM", "512")
    monkeypatch.setenv("STUDIO_MATERIAL_REF_CROP_MODE", "center_square")
    out = tmp_path / "sq.png"
    sz = normalize(src, out, material=True)
    assert sz == (512, 512)


def test_issue19_material_order_env(tmp_path, monkeypatch):
    from studio.v22 import build_material_placement_plan

    for fam in ("wood", "acp", "marble"):
        (tmp_path / f"{fam}.png").write_bytes(b"png")
    cfg = {
        "building_type": "residential",
        "direct_material_options": {
            "1": [
                {"id": "W1", "name": "Wood", "family": "wood", "role": "primary wood", "reference": "wood.png"},
                {"id": "A1", "name": "ACP", "family": "acp", "role": "primary acp", "reference": "acp.png"},
                {"id": "M1", "name": "Marble", "family": "marble", "role": "marble accent", "reference": "marble.png"},
            ]
        },
    }
    monkeypatch.setenv("STUDIO_V22_MATERIAL_ORDER", "marble,acp,wood")
    plan = build_material_placement_plan(tmp_path, cfg, 1)
    assert [a["family"] for a in plan["assignments"]] == ["marble", "acp", "wood"]


def test_issue20_and_21_kv_cache_and_dynamic_shift():
    from studio.workflows import qwen21_dynamic_shift, v22_material_pass_graph

    g = v22_material_pass_graph("d.png", ["w.png"], "p", 42, "pre", cache_device="gpu", cache_dtype="default")
    assert g["8"]["inputs"]["device"] == "gpu"
    assert g["8"]["inputs"]["dtype"] == "default"

    assert abs(qwen21_dynamic_shift(1280, 960) - 0.729) < 0.002
    assert abs(qwen21_dynamic_shift(1024, 1024) - 0.694) < 0.002


def test_structured_vision_recognition_states_and_absence_policy(tmp_path, monkeypatch):
    from studio.v22 import build_material_placement_plan

    base_img = tmp_path / "design_1.png"
    base_img.write_bytes(b"png")
    for fam in ("wood", "acp", "marble"):
        (tmp_path / f"{fam}.png").write_bytes(b"png")

    cfg = {
        "building_type": "residential",
        "direct_material_options": {
            "1": [
                {"id": "W1", "name": "Oak", "family": "wood", "role": "primary wood", "reference": "wood.png"},
                {"id": "A1", "name": "Bronze", "family": "acp", "role": "primary acp", "reference": "acp.png"},
                {"id": "M1", "name": "Travertine", "family": "marble", "role": "marble accent", "reference": "marble.png"},
            ]
        },
    }

    def fake_structured_vision(path, prompt):
        return {
            "wood": {
                "present": True,
                "confidence": 0.91,
                "surfaces": [{"description": "Upper-floor vertical timber panels", "bbox": [650, 120, 870, 530]}],
            },
            "acp": {
                "present": None,
                "confidence": 0.35,
                "surfaces": [],
            },
            "marble": {
                "present": False,
                "confidence": 0.84,
                "surfaces": [],
            },
            "exclude": ["main_gate"],
            "protected_boxes": [[100, 600, 400, 950]],
        }

    monkeypatch.setenv("STUDIO_V22_ABSENT_MATERIAL_POLICY", "skip")
    plan = build_material_placement_plan(tmp_path, cfg, 1, base_image_path=base_img, vision_analyze_fn=fake_structured_vision)
    by_fam = {a["family"]: a for a in plan["assignments"]}
    assert by_fam["wood"]["architectural_location"] == "Upper-floor vertical timber panels"
    assert by_fam["wood"]["recognition_status"] == "present"
    assert by_fam["acp"]["recognition_status"] == "uncertain"
    assert by_fam["marble"]["recognition_status"] == "absent"
    assert by_fam["marble"]["location_source"] == "conditional_fallback"
    assert not plan["unassigned"]
    assert plan["vision_recognition"]["families"]["marble"]["status"] == "absent"
