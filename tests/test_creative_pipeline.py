"""Current workflow tests with HTTP simulation; these do not score GPU image quality."""
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from cli import main, ask_design_preferences
from studio import prompts
from studio.comfy import ComfyClient
from studio.materials import random_product_options
from studio.pipeline import Pipeline, create_project, create_design_variation
from studio.settings import CREATIVE_PIPELINE
from studio.storage import atomic_json, digest, reference_names, product_list
from test_pipeline import FakeComfySession, png


class CreativePipelineTests(unittest.TestCase):
    def setUp(self):
        mode = patch('studio.pipeline.DEFAULT_PIPELINE', CREATIVE_PIPELINE)
        mode.start()
        self.addCleanup(mode.stop)

    def fixture(self, root, seed=42):
        (root / 'building.png').write_bytes(png('white', (1001, 777)))
        catalog = {}
        for kind, channel in (('wood', 0), ('marble', 1)):
            catalog[kind] = []
            for i in range(4):
                path = f'{kind}_{i}.png'
                color = [30, 30, 30]
                color[channel] = 70 + i * 40
                (root / path).write_bytes(png(tuple(color)))
                catalog[kind].append({'id': f'{kind}{i}', 'name': f'{kind} {i}', 'path': path})
        atomic_json(root / 'products/catalog.json', catalog)
        with patch('studio.pipeline.ROOT', root):
            project = create_project(root / 'projects/project', root / 'building.png', 'residential', 'modern', seed=seed)
        backend = ComfyClient(data_dir=root)
        backend.session = FakeComfySession()
        return project, backend, Pipeline(project, backend), catalog

    def test_two_independent_designs_then_matching_bf16_products(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            with patch('studio.pipeline.random_product_options', side_effect=AssertionError('never reroll')):
                pipeline.prepare_options()
            cfg, graphs = pipeline.config, backend.session.graphs
            self.assertEqual(cfg['image_pipeline'], CREATIVE_PIPELINE)
            self.assertEqual(cfg['version'], 16)
            self.assertIn('independent house in a modern theme', cfg['design_prompt'])
            self.assertTrue(all('Show both wood and marble' in p and '%' not in p for p in cfg['material_prompts'].values()))
            self.assertEqual(len(graphs), 5)
            self.assertEqual([g['1']['inputs']['unet_name'] for g in graphs],
                             ['qwen_image_edit_2511_bf16.safetensors'] * 3 + ['qwen_image_2.1_bf16.safetensors'] * 2)
            self.assertEqual(graphs[0]['11']['inputs']['steps'], 25)
            clean = 'studio_' + digest(pipeline.model_image('cleaned.png')) + '.png'
            product_uploads = {'studio_' + digest(project / n) + '.png' for kind in ('wood', 'marble')
                               for n in reference_names(cfg, kind)}
            for submitted in backend.session.uploads_at_submit[:3]:
                self.assertFalse(product_uploads.intersection(submitted))
            for option in (1, 2):
                design, final = graphs[option], graphs[option + 2]
                self.assertEqual(design['4']['inputs']['image'], clean)
                self.assertEqual(len([n for n in design.values() if n['class_type'] == 'LoadImage']), 1)
                self.assertEqual(design['11']['inputs']['seed'], 42 + option)
                self.assertEqual(design['11']['inputs']['denoise'], 1.0)
                self.assertEqual(design['11']['inputs']['steps'], 40)
                self.assertEqual(design['11']['inputs']['latent_image'], ['8',0])
                self.assertEqual(design['8']['inputs']['pixels'], ['5',0])
                self.assertEqual(design['5']['inputs']['crop'], 'disabled')
                self.assertEqual(final['9']['inputs']['denoise'], 1.0)
                self.assertEqual(final['9']['inputs']['steps'], 40)
                self.assertEqual(final['9']['inputs']['cfg'], 1.0)
                self.assertEqual(final['9']['inputs']['latent_image'], ['7',2])
                self.assertNotIn('studio_source_latent', final)
                self.assertEqual(final['8']['inputs']['device'], 'off')
                self.assertEqual(final['8']['inputs']['dtype'], 'default')
                self.assertEqual(final['7']['inputs']['resolution'], 0)
                self.assertEqual(design['7']['inputs']['prompt'], prompts.DESIGN_NEGATIVE)
                self.assertNotIn('text', design['7']['inputs']['prompt'])
                state = json.loads((project / f'state/design_{option}.json').read_text())
                self.assertEqual(final['4']['inputs']['image'], 'studio_' + state['sha256'] + '.png')
                self.assertEqual(final['2']['inputs']['clip_name'], 'qwen3vl_8b_bf16.safetensors')
                self.assertEqual(final['3']['inputs']['vae_name'], 'qwen_image_2.1_vae_bf16.safetensors')
                self.assertEqual(final['9']['inputs']['seed'], 142 + option)
                names = reference_names(cfg, 'wood', option) + reference_names(cfg, 'marble', option)
                for index, name in enumerate(names, 2):
                    ref = final['7']['inputs'][f'images.image_{index}'][0]
                    self.assertEqual(final[ref]['inputs']['image'], 'studio_' + digest(project / name) + '.png')
                self.assertNotIn(f'images.image_{len(names) + 2}', final['7']['inputs'])
                self.assertNotIn('discarded_after_2_1', state)
                self.assertTrue((project / f'design_{option}.png').exists())
                self.assertTrue(pipeline.model_image(f'design_{option}.png').exists())
                with Image.open(project / f'option_{option}.png') as image:
                    self.assertEqual(image.size, (1001, 777))
            self.assertEqual(graphs[1]['6']['inputs']['prompt'], graphs[2]['6']['inputs']['prompt'])
            self.assertFalse(list(project.glob('reference_*.png')))
            for kind in ('wood', 'marble'):
                a, b = ({p['id'] for p in product_list(cfg, kind, i)} for i in (1, 2))
                self.assertNotEqual(a, b)

    def test_second_design_failure_keeps_first_and_never_starts_materials(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            backend.session.fail_ids.add('3')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                pipeline.prepare_options()
            first = digest(project / 'design_1.png')
            self.assertFalse((project / 'option_1.png').exists())
            backend.session.fail_ids.clear()
            with patch.object(Pipeline, 'discard_design', return_value=False):
                Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(digest(project / 'design_1.png'), first)
            self.assertEqual(len(backend.session.graphs), 6)

    def test_second_material_failure_retains_both_designs_and_same_products(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            mixes = pipeline.config['material_options']
            backend.session.fail_ids.add('5')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                pipeline.prepare_options()
            self.assertTrue((project / 'design_1.png').exists())
            self.assertTrue((project / 'design_2.png').exists())
            first = digest(project / 'option_1.png')
            backend.session.fail_ids.clear()
            resumed = Pipeline(project, backend, retry_failed=True)
            with patch('studio.pipeline.random_product_options', side_effect=AssertionError('never reroll')):
                resumed.prepare_options()
            self.assertEqual(first, digest(project / 'option_1.png'))
            self.assertEqual(mixes, resumed.config['material_options'])
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertTrue((project / 'design_2.png').exists())

    def test_exact_copies_fail_at_either_stage_and_explicit_retry_works(self):
        for copy_id, stage in (('2', 'design_1'), ('4', 'option_1')):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temp:
                project, backend, pipeline, _ = self.fixture(Path(temp))
                self.assertFalse(pipeline.config['optional_material_accents'])
                backend.session.copy_input_ids.add(copy_id)
                with self.assertRaisesRegex(RuntimeError, 'exact copy'):
                    pipeline.prepare_options()
                self.assertFalse((project / f'{stage}.png').exists())
                self.assertEqual(json.loads((project / f'state/{stage}.json').read_text())['status'], 'FAILED')
                backend.session.copy_input_ids.clear()
                Pipeline(project, backend, retry_failed=True).prepare_options()
                self.assertTrue(pipeline.verified_option(1))
                self.assertTrue(pipeline.verified_option(2))
                self.assertEqual(len(backend.session.graphs), 6)

    def test_export_failure_keeps_design_until_verified_final_and_recovers(self):
        from studio.images import restore_framing
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            def export(raw, destination, geometry):
                if destination.name == 'option_1.png':
                    raise RuntimeError('interrupted export')
                return restore_framing(raw, destination, geometry)
            with patch('studio.pipeline.restore_framing', side_effect=export):
                with self.assertRaisesRegex(RuntimeError, 'interrupted export'):
                    pipeline.prepare_options()
            self.assertTrue((project / 'design_1.png').exists())
            Pipeline(project, backend).prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            self.assertTrue((project / 'design_1.png').exists())

    def test_resume_restores_final_exports_and_packages_saved_designs(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            pipeline.prepare_options()
            expected = digest(project / 'option_1.png')
            (project / 'option_1.png').write_bytes(b'corrupt')
            (project / 'option_2.png').unlink()
            with patch('studio.prompts.elevation_prompt', side_effect=AssertionError('no new design')):
                Pipeline(project, backend).prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            self.assertEqual(expected, digest(project / 'option_1.png'))
            archive = pipeline.make_video(2)
            self.assertEqual(len(backend.session.graphs), 6)
            with zipfile.ZipFile(archive) as zipped:
                names = zipped.namelist()
                self.assertFalse(any('/reference_' in n or '/state/' in n or '/model/' in n for n in names))
                for option in (1, 2):
                    self.assertEqual(zipped.read(f'project/design_{option}.png'), (project/f'design_{option}.png').read_bytes())
                self.assertTrue(any(n.endswith('/cleaned.png') for n in names))
                self.assertTrue(any(n.endswith('/option_2.png') for n in names))
                summary = zipped.read('project/project_summary.txt').decode()
                for option in (1, 2):
                    self.assertIn(f'Option {option} products:', summary)
                    for kind in ('wood', 'marble'):
                        for product in product_list(pipeline.config, kind, option):
                            self.assertIn(product['name'], summary)

    def test_material_sets_are_distinct_repeatable_and_order_independent(self):
        with tempfile.TemporaryDirectory() as temp:
            _, _, _, catalog = self.fixture(Path(temp))
            for seed in range(100):
                choices = random_product_options(catalog, seed)
                self.assertEqual(choices, random_product_options({k: list(reversed(v)) for k, v in catalog.items()}, seed))
                for kind in ('wood', 'marble'):
                    a, b = ({p['id'] for p in choices[str(i)][kind]} for i in (1, 2))
                    self.assertNotEqual(a, b)
                    self.assertIn(len(a), (2, 3))
                    self.assertIn(len(b), (2, 3))
            small = {k: v[:3] for k, v in catalog.items()}
            for seed in range(30):
                choices = random_product_options(small, seed)
                for kind in small:
                    self.assertNotEqual({p['id'] for p in choices['1'][kind]}, {p['id'] for p in choices['2'][kind]})
            with self.assertRaisesRegex(ValueError, 'at least three'):
                random_product_options({k: v[:2] for k, v in catalog.items()}, 42)

    def test_prompts_are_short_and_auto_does_not_prescribe_design_details(self):
        for kind, subtypes in prompts.BUILDING_SUBTYPES.items():
            for subtype in subtypes:
                for theme in prompts.THEMES[kind]:
                    brief = prompts.elevation_prompt(kind, theme, subtype)
                    self.assertLess(len(brief.split()), 65)
                    for forbidden in ('reference design', 'generic wood', 'small', 'mostly', 'grooves', 'Vertical accents', 'plaster'):
                        self.assertNotIn(forbidden, brief)
                    self.assertIn('Create a front elevation design', brief)
                    self.assertIn(kind, brief)
                    self.assertIn(prompts.DESIGN_STRUCTURE, brief)
                    for palette in prompts.PALETTES:
                        for finish in prompts.FINISHES:
                            selected = prompts.elevation_prompt(kind, theme, subtype, 'ALEX', palette, finish)
                            self.assertLess(len(selected.split()), 95)
                            if palette != 'auto':
                                self.assertIn(prompts.PALETTES[palette][1], selected)
                            self.assertIn('"ALEX"', selected)
        material = prompts.material_prompt(3, 3)
        self.assertIn('painted areas', material)
        self.assertIn('<image7>', material)
        self.assertLess(len(material.split()), 90)

    def test_legacy_optional_product_pass_keeps_saved_behavior(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            pipeline.config.update(version=11, optional_material_accents=True)
            atomic_json(project/'project.json',pipeline.config)
            backend.session.copy_input_ids.add('4')
            pipeline.prepare_options()
            state=json.loads((project/'state/option_1.json').read_text())
            self.assertTrue(state['matches_base_design'])
            self.assertTrue(pipeline.verified_option(1))
            self.assertTrue((project/'design_1.png').exists())
            self.assertEqual(len(backend.session.graphs),5)

    def test_prompts_have_no_material_quota_and_explicit_no_reframing(self):
        for kind, subtypes in prompts.BUILDING_SUBTYPES.items():
            for subtype in subtypes:
                brief=prompts.balanced_elevation_prompt(kind,next(iter(prompts.THEMES[kind])),subtype)
                self.assertNotIn('%',brief)
                self.assertIn('Create a front elevation design',brief)
                self.assertIn(prompts.DESIGN_STRUCTURE,brief)
                for material in ('wood', 'stone', 'marble', 'ACP', 'plaster'):
                    self.assertNotIn(material,brief)
                self.assertLess(len(brief.split()),60)
        product=prompts.balanced_material_prompt(3,3)
        self.assertNotIn('%',product)
        self.assertIn('marbles <image5>',product)
        self.assertIn('even where no stone is currently present',product)
        self.assertNotIn('designed stone accent',product)
        self.assertIn('No added panels',product)
        self.assertIn('Keep most walls painted and retain ACP',product)
        self.assertLess(len(product.split()),115)

    def test_manifest_and_default_graph_use_real_bf16_files(self):
        from studio.storage import ROOT
        from studio.workflows import product_graph
        models = json.loads((ROOT / 'models.json').read_text())
        qwen21 = [m['file'] for m in models if m['repo'] == 'Comfy-Org/Qwen-Image-2.1']
        self.assertEqual(len(qwen21), 3)
        self.assertTrue(all('bf16' in filename and 'int8' not in filename for filename in qwen21))
        graph = product_graph('design', 'wood', 'marble', 'test', 42, 'x')
        self.assertEqual(graph['1']['inputs']['weight_dtype'], 'default')
        self.assertIn('bf16', graph['1']['inputs']['unet_name'])
        self.assertIn('bf16', graph['2']['inputs']['clip_name'])

    def test_requested_marble_token_resolves_to_marble_for_each_reference_count(self):
        from studio.workflows import product_graph
        for wood_count in (1, 2, 3, 11):
            for marble_count in (1, 2, 4):
                woods = [f'wood_{i}.png' for i in range(wood_count)]
                marbles = [f'marble_{i}.png' for i in range(marble_count)]
                prompt = prompts.balanced_material_prompt(wood_count, marble_count)
                graph = product_graph('design.png', woods, marbles, prompt, 42, 'check', source_denoise=.60)
                token = wood_count + 2
                self.assertIn(f'marbles <image{token}>', prompt)
                ref = graph['7']['inputs'][f'images.image_{token}'][0]
                self.assertEqual(graph[ref]['inputs']['image'], 'marble_0.png')
                self.assertNotIn('including either whole group', prompt)

    def test_refresh_upgrades_finish_brief_without_mutating_previous_round(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project, backend, pipeline, _ = self.fixture(root)
            pipeline.prepare_options()
            old = json.loads((project/'project.json').read_text())
            old.update(version=11, design_prompt='old creative brief',
                       material_prompts={'1': 'omit marble', '2': 'omit marble'},
                       sampling={'design_denoise': .85, 'material_denoise': .75}, optional_material_accents=True)
            atomic_json(project/'project.json', old)
            before = {str(path.relative_to(project)): digest(path) for path in project.rglob('*') if path.is_file()}
            child = root/'round_2'
            with patch('studio.pipeline.ROOT', root):
                create_design_variation(child, project, 2)
            refreshed = Pipeline(child, backend)
            refreshed.prepare_options()
            self.assertIn('Create a front elevation design', refreshed.config['design_prompt'])
            self.assertTrue(all('Show both wood and marble' in prompt for prompt in refreshed.config['material_prompts'].values()))
            self.assertFalse(refreshed.config['optional_material_accents'])
            self.assertIsNone(refreshed.config['sampling']['material_denoise'])
            self.assertEqual(refreshed.config['sampling']['material_steps'], 40)
            self.assertEqual(digest(child/'cleaned.png'), digest(project/'cleaned.png'))
            self.assertEqual(before, {str(path.relative_to(project)): digest(path) for path in project.rglob('*') if path.is_file()})
            self.assertEqual(len(backend.session.graphs), 9)  # No new cleanup; four fresh design/material passes.

    def test_current_cli_asks_no_material_questions_and_reaches_new_pipeline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, backend, _, _ = self.fixture(root)
            with patch('sys.argv', ['cli.py', '--image', str(root / 'building.png'), '--seed', '42', '--no-tunnel']), \
                 patch.dict(os.environ, {'DATA_DIR': str(root), 'MATERIAL_REPORTS': '0'}), patch('studio.pipeline.ROOT', root), \
                 patch('cli.ComfyClient', return_value=backend), patch.object(backend, 'preflight'), \
                 patch('cli.Preview') as preview, patch('builtins.print'), \
                 patch('builtins.input', side_effect=['1', 'house', 'modern', '', '', '0']) as questions:
                preview.return_value.start.return_value = 'http://example.test/token/'
                main()
            self.assertEqual(questions.call_count, 6)
            self.assertEqual(len(backend.session.graphs), 5)
            design = backend.session.graphs[1]['6']['inputs']['prompt']
            self.assertNotIn('Finish:', design)
            self.assertNotIn('Colors:', design)
            self.assertIn('independent house in a modern theme', design)

    def test_refresh_recleans_original_when_parent_cleanup_brief_is_obsolete(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project, backend, pipeline, _ = self.fixture(root)
            pipeline.prepare_options()
            old = json.loads((project/'project.json').read_text())
            old.pop('cleanup_prompt')  # Actual projects from the previous release did not save this field.
            atomic_json(project/'project.json', old)
            before = {str(p.relative_to(project)): digest(p) for p in project.rglob('*') if p.is_file()}
            child = root/'round_2'
            with patch('studio.pipeline.ROOT', root):
                create_design_variation(child, project, 2)
            new = Pipeline(child, backend)
            self.assertNotIn('reused_cleanup', new.config)
            self.assertFalse((child/'cleaned.png').exists())
            new.prepare_options()
            graph = backend.session.graphs[5]
            self.assertEqual(graph['6']['inputs']['prompt'], prompts.CLEANUP)
            self.assertEqual(graph['4']['inputs']['image'], 'studio_' + digest(child/'working.png') + '.png')
            self.assertEqual(graph['11']['inputs']['steps'], 25)
            self.assertEqual(len(backend.session.graphs), 10)
            self.assertEqual(before, {str(p.relative_to(project)): digest(p) for p in project.rglob('*') if p.is_file()})
            # A following round can reuse cleanup produced with these same instructions.
            with patch('studio.pipeline.ROOT', root):
                create_design_variation(root/'round_3', child, 3)
            Pipeline(root/'round_3', backend).prepare_options()
            self.assertEqual(len(backend.session.graphs), 14)

    def test_no_logos_in_current_design_material_and_video_prompts(self):
        for kind in ('residential', 'commercial'):
            prompt = prompts.elevation_prompt(kind, 'minimal')
            self.assertIn(prompts.NO_LOGOS, prompt)
            self.assertNotIn('ALEX', prompt)
            self.assertNotIn('Logo panel', prompt)
        named = prompts.elevation_prompt('commercial', 'minimal', business_name='My Cafe')
        self.assertIn('Plain signboard text: "My Cafe"', named)
        self.assertIn(prompts.NO_LOGOS, named)
        self.assertIn(prompts.NO_LOGOS, prompts.balanced_material_prompt(2, 3))
        self.assertIn('No logos', prompts.video_prompt())

    def test_random_seed_and_per_option_materials_are_saved_once(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('studio.settings.secrets.randbelow', return_value=3456) as random_seed:
                project, backend, pipeline, _ = self.fixture(Path(temp), seed=-1)
                choices = pipeline.config['material_options']
                pipeline.prepare_options()
                resumed = Pipeline(project, backend)
                resumed.prepare_options()
            random_seed.assert_called_once()
            self.assertEqual(resumed.config['seed'], 3456)
            self.assertEqual(resumed.config['requested_seed'], -1)
            self.assertEqual(choices, resumed.config['material_options'])
            self.assertEqual(len(backend.session.graphs), 5)


if __name__ == '__main__':
    unittest.main()
