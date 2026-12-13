"""Direct-design and runtime reset regressions; model inference is simulated."""
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from studio import prompts
from studio.pipeline import Pipeline, create_design_variation
from studio.quality import generation_details
from studio.settings import DIRECT_PIPELINE, CREATIVE_PIPELINE
from studio.storage import digest, reference_names, atomic_json
from studio.webapp import StudioManager, package_images
import test_creative_pipeline as creative_fixtures


class DirectPipelineTests(unittest.TestCase):
    def setUp(self):
        mode = patch('studio.pipeline.DEFAULT_PIPELINE', DIRECT_PIPELINE)
        mode.start()
        self.addCleanup(mode.stop)

    def fixture(self, root):
        return creative_fixtures.CreativePipelineTests().fixture(root)

    def test_direct_graphs_inputs_steps_exports_and_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project, backend, pipeline, _ = self.fixture(root)
            pipeline.prepare_options()
            cfg, graphs = pipeline.config, backend.session.graphs
            self.assertEqual(cfg['image_pipeline'], DIRECT_PIPELINE)
            self.assertEqual(len(graphs), 3)
            self.assertEqual(graphs[0]['11']['inputs']['steps'], 25)
            self.assertEqual(graphs[0]['6']['inputs']['prompt'], prompts.CLEANUP)
            clean = 'studio_' + digest(pipeline.model_image('cleaned.png')) + '.png'
            for i in (1, 2):
                graph = graphs[i]
                self.assertEqual(graph['1']['inputs']['unet_name'], 'qwen_image_2.1_bf16.safetensors')
                self.assertEqual(graph['2']['inputs']['clip_name'], 'qwen3vl_8b_bf16.safetensors')
                self.assertEqual(graph['4']['inputs']['image'], clean)
                self.assertEqual(graph['9']['inputs']['steps'], 60)
                self.assertEqual(graph['9']['inputs']['denoise'], 1.0)
                self.assertEqual(graph['9']['inputs']['cfg'], 1.0)
                self.assertEqual(graph['9']['inputs']['latent_image'], ['7', 2])
                self.assertEqual(graph['8']['inputs']['device'], 'off')
                self.assertEqual(graph['9']['inputs']['seed'], cfg['seed'] + 100 + i)
                self.assertEqual(graph['7']['inputs']['prompt'], cfg['material_prompts'][str(i)])
                refs = reference_names(cfg, 'wood', i) + reference_names(cfg, 'marble', i)
                for index, name in enumerate(refs, 2):
                    node = graph['7']['inputs'][f'images.image_{index}'][0]
                    self.assertEqual(graph[node]['inputs']['image'], 'studio_' + digest(project / name) + '.png')
            self.assertFalse(list(project.glob('design_*.png')))
            saved = {p.name: digest(p) for p in project.glob('*.png')}
            Pipeline(project, backend).prepare_options()
            self.assertEqual(len(graphs), 3)
            self.assertEqual(saved, {p.name: digest(p) for p in project.glob('*.png')})
            snapshot = StudioManager(root, backend_factory=lambda: backend).snapshot(project.name)
            self.assertEqual([s['key'] for s in snapshot['stages']][:3], ['cleaned', 'option_1', 'option_2'])
            self.assertNotIn('design_1', [s['key'] for s in snapshot['stages']])
            self.assertTrue(snapshot['images_ready'])
            self.assertFalse(snapshot['has_base_design_stage'])
            with zipfile.ZipFile(package_images(project)) as archive:
                detail = json.loads(archive.read(project.name + '/generation_details.json'))
                for i in (1, 2):
                    self.assertIn(project.name + f'/option_{i}.png', archive.namelist())
                    self.assertNotIn(project.name + f'/design_{i}.png', archive.namelist())
                    self.assertEqual(detail['stages'][f'option_{i}']['reference_order'][0], 'cleaned.png')
                    self.assertTrue(detail['stages'][f'option_{i}']['memory_release_requested_before_submit'])

    def test_failed_second_design_retry_keeps_first_and_same_products(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            backend.session.fail_ids.add('3')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                pipeline.prepare_options()
            first = digest(project / 'option_1.png')
            with self.assertRaisesRegex(RuntimeError, 'previous stage failed'):
                Pipeline(project, backend).prepare_options()
            backend.session.fail_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(first, digest(project / 'option_1.png'))
            self.assertEqual(len(backend.session.graphs), 4)
            self.assertEqual(backend.session.graphs[2], backend.session.graphs[3])

    def test_exact_cleanup_copy_fails_and_can_be_retried(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            backend.session.copy_input_ids.add('2')
            with self.assertRaisesRegex(RuntimeError, 'exact copy'):
                pipeline.prepare_options()
            self.assertFalse((project / 'option_1.png').exists())
            backend.session.copy_input_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertTrue(pipeline.verified_option(1))

    def test_refresh_old_creative_project_uses_direct_designs_without_mutating_parent(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch('studio.pipeline.DEFAULT_PIPELINE', CREATIVE_PIPELINE):
                project, backend, pipeline, _ = self.fixture(root)
            pipeline.prepare_options()
            previous = {str(p.relative_to(project)): digest(p) for p in project.rglob('*') if p.is_file()}
            child = root / 'projects/next'
            with patch('studio.pipeline.ROOT', root):
                create_design_variation(child, project, 2)
            fresh = Pipeline(child, backend)
            self.assertEqual(fresh.config['image_pipeline'], DIRECT_PIPELINE)
            self.assertIn('reused_cleanup', fresh.config)
            fresh.prepare_options()
            self.assertEqual(len(backend.session.graphs), 7)
            self.assertEqual(previous, {str(p.relative_to(project)): digest(p) for p in project.rglob('*') if p.is_file()})
            self.assertNotEqual(pipeline.config['seed'], fresh.config['seed'])

    def test_direct_prompt_keeps_questionnaire_and_suitable_accents(self):
        text = prompts.direct_design_prompt('commercial', 'tropical', 2, 3, 'cafe', 'My Cafe', 'sage', 'gloss')
        for expected in ('commercial cafe', 'tropical', '<image1>', '<image6>', 'My Cafe', 'sage', 'gloss accents',
                         'paint, plaster and ACP', 'no coverage quota', prompts.PHOTO_EDIT, prompts.NO_LOGOS):
            self.assertIn(expected, text)
        self.assertNotIn('Replace only wood', text)
        self.assertNotIn('30%', text)


class RuntimeMemoryTests(unittest.TestCase):
    def fixture(self, root):
        with patch('studio.pipeline.DEFAULT_PIPELINE', CREATIVE_PIPELINE):
            return creative_fixtures.CreativePipelineTests().fixture(root)

    def test_every_new_generation_requests_release_before_and_after(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            pipeline.prepare_options()
            relevant = [(route, payload) for method, route, payload in backend.session.calls if method == 'POST' and route in ('/free', '/prompt')]
            for i, (route, _) in enumerate(relevant):
                if route == '/prompt':
                    self.assertEqual(relevant[i-1], ('/free', {'unload_models': True, 'free_memory': True}))
                    self.assertEqual(relevant[i+1][0], '/free')
            self.assertTrue(all(v['memory_release_requested_before_submit'] for v in generation_details(project)['stages'].values()))

    def test_busy_engine_is_neither_cleared_nor_submitted(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            with patch.object(backend, 'idle', return_value=False):
                with self.assertRaisesRegex(RuntimeError, 'another job'):
                    pipeline.prepare_options()
            self.assertFalse([r for _, r, _ in backend.session.calls if r in ('/free', '/prompt')])

    def test_release_failure_prevents_new_job(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            with patch.object(backend, 'release', side_effect=RuntimeError('free unavailable')):
                with self.assertRaisesRegex(RuntimeError, 'free unavailable'):
                    pipeline.prepare_options()
            self.assertEqual(backend.session.graphs, [])
            self.assertFalse((project / 'state/cleaned.json').exists())

    def test_resuming_known_job_does_not_clear_a_running_engine(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline, _ = self.fixture(Path(temp))
            with patch.object(backend, 'wait', side_effect=RuntimeError('temporary read failure')):
                with self.assertRaisesRegex(RuntimeError, 'temporary read'):
                    pipeline.prepare_options()
            before = len([r for _, r, _ in backend.session.calls if r == '/free'])
            with patch.object(backend, 'idle', return_value=False):
                self.assertTrue(Pipeline(project, backend).reuse_saved('cleaned.png'))
            self.assertEqual(before, len([r for _, r, _ in backend.session.calls if r == '/free']))
            self.assertEqual(len(backend.session.graphs), 1)

    def test_startup_disables_node_result_cache(self):
        import scripts.start_comfy as startup
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp); comfy = root / 'comfy'; comfy.mkdir(); (comfy / 'main.py').touch()
            (root / 'models.json').write_text('[]')
            with patch.object(startup, 'ROOT', root), patch.dict(os.environ, {'DATA_DIR': str(root / 'data'), 'COMFYUI_DIR': str(comfy), 'COMFYUI_PORT': '0'}), patch.dict('sys.modules', {'torch': SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True))}), patch.object(startup.os, 'chdir'), patch.object(startup.os, 'execv') as run:
                startup.main()
            self.assertIn('--cache-classic', run.call_args.args[1])
            self.assertNotIn('--cache-lru', run.call_args.args[1])
