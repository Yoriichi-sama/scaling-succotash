import base64
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from cli import ask_design_preferences, parse_args, main

from PIL import Image, ImageChops
import requests

from studio import prompts, workflows
from studio.images import prepare_building, restore_framing
from studio.materials import random_products
from studio.comfy import ComfyClient
from studio.pipeline import Pipeline, create_project as create_current_project
from studio.preview import make_handler
from studio.storage import atomic_json, digest, gpu_lock, package_project
from studio.settings import resolve_seed, validate_seed, SEED_LIMIT, REFERENCE_PIPELINE


def create_project(project, source, building_type, theme, wood=None, marble=None, seed=-1, **kwargs):
    """Construct old v8 fixtures so the original regression suite checks legacy resume."""
    from studio import pipeline as module
    automatic = wood is None and marble is None
    requested = seed
    if automatic:
        seed = resolve_seed(seed)
        selected = random_products(json.loads((module.ROOT / 'products/catalog.json').read_text()), seed)
        wood, marble = selected['wood'], selected['marble']
    from studio.settings import CREATIVE_PIPELINE
    kwargs.setdefault('image_pipeline', CREATIVE_PIPELINE)
    kwargs.setdefault('finish', 'matte')
    kwargs.setdefault('business_name', 'ALEX' if building_type == 'commercial' else '')
    root = create_current_project(project, source, building_type, theme, wood, marble, seed, **kwargs)
    cfg = json.loads((root / 'project.json').read_text())
    cfg.update(version=8, image_pipeline=REFERENCE_PIPELINE, requested_seed=requested)
    cfg.pop('material_options', None)
    if automatic:
        cfg['product_selection'] = {'mode': 'automatic', 'strategy': 'random-2-to-3-per-material-v1'}
    atomic_json(root / 'project.json', cfg)
    return root


def png(color, size=(192, 320)):
    buffer = io.BytesIO()
    Image.new('RGB', size, color).save(buffer, format='PNG')
    return buffer.getvalue()


class FakeComfySession:
    """HTTP-level simulation; no model invocation or generated design claim."""
    def __init__(self):
        self.calls = []
        self.graphs = []
        self.outputs = {}
        self.uploads = []
        self.upload_sizes = {}
        self.upload_pixels = {}
        self.copy_input_ids = set()
        self.near_copy_input_ids = set()
        self.uploads_at_submit = []
        self.fail = False
        self.fail_ids = set()
        self.views = []

    def request(self, method, url, **kwargs):
        route = url.split('8188')[-1]
        self.calls.append((method, route, kwargs.get('json')))
        result = {}
        raw = None
        if route == '/upload/image':
            name = kwargs['files']['image'][0]
            self.uploads.append(name)
            if not name.endswith('.mp4'):
                with Image.open(kwargs['files']['image'][1]) as image:
                    self.upload_sizes[name] = image.size
                    self.upload_pixels[name] = image.copy()
            result = {'name': name, 'subfolder': ''}
        elif route == '/prompt':
            graph = kwargs['json']['prompt']
            self.graphs.append(graph)
            self.uploads_at_submit.append(list(self.uploads))
            prompt_id = str(len(self.graphs))
            is_video = any(n['class_type'] == 'VHS_VideoCombine' for n in graph.values())
            filename = prompt_id + ('.mp4' if is_video else '.png')
            if not is_video:
                if graph.get('5', {}).get('class_type') == 'ImageScale':
                    size = (graph['5']['inputs']['width'], graph['5']['inputs']['height'])
                else:
                    size = self.upload_sizes[graph['4']['inputs']['image']]
            self.outputs[filename] = b'fake-mp4' if is_video else png(((20 * len(self.graphs)) % 256, 60, 100), size)
            if prompt_id in self.copy_input_ids:
                buffer = io.BytesIO()
                self.upload_pixels[graph['4']['inputs']['image']].save(buffer, format='PNG', compress_level=0)
                self.outputs[filename] = buffer.getvalue()
            if prompt_id in self.near_copy_input_ids:
                buffer = io.BytesIO()
                image = self.upload_pixels[graph['4']['inputs']['image']].convert('RGB')
                ImageChops.add(image, Image.new('RGB', image.size, (2, 2, 2))).save(buffer, format='PNG')
                self.outputs[filename] = buffer.getvalue()
            if graph.get('design_batch',{}).get('class_type') == 'RepeatLatentBatch':
                self.outputs[prompt_id+'-batch1.png']=png((180,40,90),size)
            result = {'prompt_id': prompt_id}
        elif route.startswith('/history/'):
            prompt_id = route.rsplit('/', 1)[1]
            if self.fail or prompt_id in self.fail_ids:
                result = {prompt_id: {'status': {'status_str': 'error', 'messages': ['out of memory']}}}
            else:
                filename = next(name for name in self.outputs if name.split('.')[0] == prompt_id)
                field = 'gifs' if filename.endswith('.mp4') else 'images'
                values=[{'filename':filename,'type':'output'}]
                if prompt_id+'-batch1.png' in self.outputs:values.append({'filename':prompt_id+'-batch1.png','type':'output'})
                result = {prompt_id: {'status': {'completed': True}, 'outputs': {'save': {field: values}}}}
        elif route == '/view':
            self.views.append(kwargs['params']['filename'])
            raw = self.outputs[kwargs['params']['filename']]
        elif route == '/queue':
            result = {'queue_running': [], 'queue_pending': []}
        response = requests.Response()
        response.status_code = 200
        response._content = raw if raw is not None else json.dumps(result).encode()
        response._content_consumed = True
        return response


class GraphTests(unittest.TestCase):
    def test_reference_graph_has_only_cleaned_building_and_no_product_inputs(self):
        graph = workflows.reference_graph('cleaned.png', prompts.design_prompt('residential', 'minimal', 1), 42, 'test/reference')
        self.assertEqual([n['inputs']['image'] for n in graph.values() if n['class_type'] == 'LoadImage'], ['cleaned.png'])
        self.assertEqual([key for key in graph['7']['inputs'] if key.startswith('images.')], ['images.image_1'])
        self.assertEqual(graph['9']['inputs']['steps'], 25)
        self.assertEqual(graph['9']['inputs']['latent_image'], ['7', 2])
        self.assertEqual(graph['1']['inputs']['unet_name'], 'qwen_image_2.1_bf16.safetensors')

    def test_product_replacement_keeps_paint_layout_and_finish(self):
        for woods in range(1, 12):
            for marbles in range(1, 5):
                prompt = prompts.product_prompt(woods, marbles)
                self.assertIn('Replace only wood and stone finishes', prompt)
                self.assertIn('within existing accent areas; do not expand them', prompt)
                self.assertIn('painted/plastered colors, matte/gloss finish, trim, lighting, signage and material boundaries unchanged', prompt)
                self.assertIn(prompts.STRUCTURE, prompt)
                self.assertNotIn('Create a new', prompt)
                for i in range(2, 2 + woods + marbles):
                    self.assertIn(f'<image{i}>', prompt)
                self.assertLess(len(prompt.split()), 95)
    def test_cleanup_clears_site_but_retains_building_parts(self):
        for item in ('surrounding buildings', 'people', 'trees', 'vehicles', 'debris', 'garbage', 'scaffolding', 'tools',
                     'loose construction materials', 'temporary wooden/bamboo props', 'shuttering planks', 'protruding steel rods/rebar', 'permanent columns', 'beams', 'slabs', 'railings'):
            self.assertIn(item, prompts.CLEANUP)
        self.assertIn('No facade redesign', prompts.CLEANUP)
        self.assertNotIn('attached structural reinforcement', prompts.CLEANUP)
        self.assertLessEqual(len(prompts.CLEANUP.split()), 85)

    def test_reference_design_then_products_without_duplicate_building_reference(self):
        woods = [f'wood{i}.png' for i in range(11)]
        marbles = [f'marble{i}.png' for i in range(4)]
        prompt = prompts.product_prompt(11, 4)
        graph = workflows.product_graph('reference.png', woods, marbles, prompt, 1, 'test')
        for index, path in enumerate(['reference.png'] + woods + marbles, 1):
            ref = graph['7']['inputs'][f'images.image_{index}'][0]
            self.assertEqual(graph[ref]['inputs']['image'], path)
        self.assertIn('woods <image2>', prompt)
        self.assertIn('marbles <image13>', prompt)
        self.assertNotIn('images.image_17', graph['7']['inputs'])
        self.assertEqual(graph['11']['inputs']['images'], ['10', 0])
        self.assertEqual(graph['10']['inputs']['samples'], ['9', 0])
        self.assertEqual(graph['9']['inputs']['denoise'], 1)

    def test_still_angle_constraints_do_not_block_video_movement(self):
        self.assertIn(prompts.DESIGN_STRUCTURE, prompts.CLEANUP)
        self.assertIn(prompts.STRUCTURE, prompts.product_prompt())
        image_graph = workflows.edit_graph('x', prompts.CLEANUP, 1, 512, 512, 'test')
        self.assertIn('changed camera angle', image_graph['7']['inputs']['prompt'])
        for movement in prompts.CAMERA_MOVEMENTS:
            video = workflows.video_graph('x', 512, 512, 1, 'test', movement=movement)
            self.assertNotIn('changed camera angle', video['135']['inputs']['negative_prompt'])
            self.assertNotIn('No crop, zoom', video['135']['inputs']['positive_prompt'])

    def test_reference_design_covers_all_questionnaire_combinations_without_products(self):
        for kind, subtypes in prompts.BUILDING_SUBTYPES.items():
            for subtype in subtypes:
                for theme in prompts.THEMES[kind]:
                    for palette in prompts.PALETTES:
                        for finish in prompts.FINISHES:
                            for option in (1, 2):
                                prompt = prompts.design_prompt(kind, theme, option, subtype, 'ALEX', palette, finish)
                                self.assertIn('Create a new photorealistic', prompt)
                                self.assertIn('painted/plastered color blocks', prompt)
                                self.assertIn('small generic wood and stone accents', prompt)
                                self.assertIn('facade lighting', prompt)
                                self.assertIn(prompts.STRUCTURE, prompt)
                                self.assertIn(prompts.surface_choices(kind, theme, palette, finish)[1], prompt)
                                self.assertIn(prompts.FINISHES[finish][1], prompt)
                                self.assertLess(len(prompt.split()), 95)
                                self.assertNotIn('<image2>', prompt)
                                self.assertNotIn('catalogue', prompt)

    def test_auto_palette_and_explicit_override(self):
        self.assertEqual(prompts.surface_choices('residential', 'dark-luxury')[0], 'charcoal')
        self.assertEqual(prompts.surface_choices('commercial', 'tropical')[0], 'sage')
        self.assertEqual(prompts.surface_choices('residential', 'dark-luxury', 'warm-neutral')[0], 'warm-neutral')
        with self.assertRaises(ValueError):
            prompts.design_prompt('residential', 'minimal', 1, palette='not-a-palette')
        with self.assertRaises(ValueError):
            prompts.design_prompt('residential', 'minimal', 1, finish='not-a-finish')

    def test_all_subtypes_and_themes_have_short_distinct_preserving_prompts(self):
        for kind, subtypes in prompts.BUILDING_SUBTYPES.items():
            for theme in prompts.THEMES[kind]:
                seen = set()
                for subtype, (label, cue) in subtypes.items():
                    name = 'ALEX' if kind == 'commercial' else ''
                    for option in (1, 2):
                        prompt = prompts.design_prompt(kind, theme, option, subtype, name)
                        self.assertLess(len(prompt.split()), 100)
                        self.assertIn(cue.capitalize(), prompt)
                        self.assertIn(prompts.STRUCTURE, prompt)
                        self.assertNotIn(prompt, seen)
                        seen.add(prompt)
                        if kind == 'commercial':
                            self.assertIn('Plain signboard text: "ALEX"', prompt)
                        else:
                            self.assertNotIn('signboard', prompt)
            for theme in ('dark', 'luxury', 'dark-luxury', 'tropical', 'minimal', 'japandi'):
                self.assertIn(theme, prompts.THEMES[kind])

    def test_qwen21_creates_signage_and_video_preserves_it(self):
        prompt = prompts.design_prompt('commercial', 'luxury', 1, 'bakery', 'ALEX')
        self.assertIn('Plain signboard text: "ALEX"', prompt)
        self.assertIn('Entrance nameplate: "ALEX Home"', prompts.design_prompt('residential', 'minimal', 1, business_name='ALEX Home'))
        video = workflows.video_graph('x', 512, 512, 1, 'test')
        self.assertIn('Keep any plain sign text unchanged', video['135']['inputs']['positive_prompt'])
        self.assertNotIn('text', video['135']['inputs']['negative_prompt'].split(', '))

    def test_invalid_cross_type_subtypes_and_long_names_are_rejected(self):
        with self.assertRaises(ValueError):
            prompts.design_prompt('residential', 'minimal', 1, 'bakery')
        with self.assertRaises(ValueError):
            prompts.design_prompt('commercial', 'unknown', 1, 'bakery')
        for name in ('x' * 41, 'one two three four five six seven'):
            with self.assertRaises(ValueError):
                prompts.normalize_name(name)
        self.assertEqual(prompts.normalize_name(' ALEX  Cafe '), 'ALEX Cafe')
    def test_cleanup_25_steps_and_no_lightning(self):
        graph = workflows.edit_graph('source.png', prompts.CLEANUP, 42, 768, 1024, 'x')
        sampler = graph['11']['inputs']
        self.assertEqual(sampler['steps'], 25)
        self.assertEqual(sampler['cfg'], 4)
        self.assertFalse(any('Lora' in n['class_type'] for n in graph.values()))

    def test_product_refs_and_canvas_wiring(self):
        graph = workflows.product_graph('design.png', 'wood.png', 'marble.png', prompts.product_prompt(), 45, 'x')
        self.assertEqual(graph['4']['inputs']['image'], 'design.png')
        self.assertEqual(graph['5']['inputs']['image'], 'wood.png')
        self.assertEqual(graph['6']['inputs']['image'], 'marble.png')
        self.assertEqual(graph['7']['inputs']['images.image_1'], ['4', 0])
        self.assertEqual(graph['7']['inputs']['resolution'], 0)
        self.assertEqual(graph['9']['inputs']['latent_image'], ['7', 2])
        self.assertEqual(graph['9']['inputs']['cfg'], 1)

    def test_distinct_short_prompts_and_preservation(self):
        self.assertIn('trees', prompts.CLEANUP)
        for building, themes in prompts.THEMES.items():
            for theme in themes:
                a = prompts.design_prompt(building, theme, 1)
                b = prompts.design_prompt(building, theme, 2)
                self.assertNotEqual(a, b)
                self.assertLess(len(a.split()), 100)
                self.assertIn(prompts.STRUCTURE, a)
        self.assertLess(len(prompts.product_prompt().split()), 120)
        self.assertIn('<image3>', prompts.product_prompt())

    def test_all_graph_edges_resolve(self):
        graphs = [workflows.edit_graph('x', 'test', 1, 512, 512, 'check'),
                  workflows.reference_graph('x', 'test', 1, 'check'),
                  workflows.product_graph('x', 'w', 'm', 'test', 1, 'check'),
                  workflows.video_graph('x', 512, 512, 1, 'check')]
        for graph in graphs:
            for node in graph.values():
                for value in node['inputs'].values():
                    if isinstance(value, list):
                        self.assertIn(value[0], graph)

    def test_wan_steps_cfg_and_aspect(self):
        graph = workflows.video_graph('portrait.png', 480, 832, 33, 'project/video')
        self.assertEqual(graph['235']['inputs']['value'], 480)
        self.assertEqual(graph['236']['inputs']['value'], 832)
        self.assertEqual(graph['569']['inputs']['value'], 10)
        self.assertEqual(graph['570']['inputs']['cfg_scale_start'], 2)
        self.assertEqual(graph['244']['inputs']['image'], 'portrait.png')

    def test_multiple_products_have_separate_ordered_references(self):
        woods = [f'wood{i}.png' for i in range(11)]
        marbles = [f'marble{i}.png' for i in range(4)]
        graph = workflows.product_graph('building.png', woods, marbles, prompts.product_prompt(11, 4), 1, 'test')
        for index, path in enumerate(['building.png'] + woods + marbles, 1):
            ref = graph['7']['inputs'][f'images.image_{index}'][0]
            self.assertEqual(graph[ref]['inputs']['image'], path)
        self.assertIn('<image16>', graph['7']['inputs']['prompt'])
        self.assertLess(len(graph['7']['inputs']['prompt'].split()), 120)
        with self.assertRaises(ValueError):
            workflows.product_graph('x', woods + ['extra'], marbles, 'test', 1, 'test')
        with self.assertRaises(ValueError):
            workflows.product_graph('x', [], marbles, 'test', 1, 'test')

    def test_exact_video_durations_and_camera_choices(self):
        for seconds in (9, 12, 15):
            for movement in prompts.CAMERA_MOVEMENTS:
                graph = workflows.video_graph('x', 480, 832, 1, 'test', seconds, movement)
                self.assertEqual(graph['541']['inputs']['num_frames'], 16 * seconds + 1)
                self.assertEqual(graph['131']['inputs']['frame_rate'], 16)
                self.assertEqual(graph['studio_video_trim']['inputs']['length'] / 16, seconds)
                self.assertEqual(graph['131']['inputs']['images'], ['studio_video_trim', 0])
                self.assertEqual(graph['498']['inputs']['context_frames'], 81)
                self.assertEqual(graph['498']['inputs']['context_overlap'], 24)
                self.assertEqual(graph['135']['inputs']['positive_prompt'], prompts.video_prompt(movement))
                self.assertLess(len(prompts.video_prompt(movement).split()), 55)
        with self.assertRaises(ValueError):
            workflows.video_graph('x', 480, 832, 1, 'test', 3)



class MaterialSelectionTests(unittest.TestCase):
    def catalog(self):
        return {kind: [{'id': f'{kind}{i}', 'name': f'Product {i}', 'path': f'{kind}/{i}.png'} for i in range(count)]
                for kind, count in (('wood', 11), ('marble', 4))}

    def test_multiple_unique_products_vary_with_seed_and_cover_catalogue(self):
        catalog = self.catalog()
        seen = {kind: set() for kind in catalog}
        sizes = {kind: set() for kind in catalog}
        mixes = set()
        for seed in range(100):
            selection = random_products(catalog, seed)
            mix = []
            for kind, products in selection.items():
                ids = [p['id'] for p in products]
                self.assertIn(len(ids), (2, 3))
                self.assertEqual(len(ids), len(set(ids)))
                self.assertTrue(all(p in catalog[kind] for p in products))
                seen[kind].update(ids)
                sizes[kind].add(len(ids))
                mix.extend(ids)
            mixes.add(tuple(mix))
        self.assertGreater(len(mixes), 5)
        for kind in catalog:
            self.assertEqual(seen[kind], {p['id'] for p in catalog[kind]})
            self.assertEqual(sizes[kind], {2, 3})

    def test_fixed_seed_repeatable_despite_catalogue_order_or_global_randomness(self):
        import random
        catalog = self.catalog()
        original = json.dumps(catalog)
        first = random_products(catalog, 42)
        random.seed(999); random.random()
        self.assertEqual(first, random_products(catalog, 42))
        self.assertEqual(first, random_products({kind: list(reversed(products)) for kind, products in catalog.items()}, 42))
        self.assertEqual(json.dumps(catalog), original)

    def test_two_product_catalogue_and_invalid_catalogues(self):
        catalog = {kind: products[:2] for kind, products in self.catalog().items()}
        self.assertTrue(all(len(products) == 2 for products in random_products(catalog, 0).values()))
        with self.assertRaisesRegex(ValueError, 'Resolve'):
            random_products(catalog, -1)
        for malformed in ({**catalog, 'wood': catalog['wood'][:1]},
                          {**catalog, 'marble': [catalog['marble'][0]] * 2},
                          {**catalog, 'marble': [{}, {}]}):
            with self.assertRaises(ValueError):
                random_products(malformed, 0)


class FramingTests(unittest.TestCase):
    def test_padding_preserves_all_pixels_without_stretch_and_round_trips(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = Image.new('RGB', (1001, 777), 'white')
            source.paste('red', (0, 0, 17, 777))
            source.paste('blue', (901, 677, 1001, 777))
            source.save(root / 'original.png')
            geometry = prepare_building(root / 'original.png', root / 'working.png')
            self.assertEqual(geometry['source_size'], [1001, 777])
            self.assertEqual(geometry['model_size'], [1024, 800])
            with Image.open(root / 'working.png') as padded:
                self.assertEqual(padded.crop(geometry['content_box']).tobytes(), source.tobytes())
                self.assertEqual(padded.getpixel((0, 0)), (255, 0, 0))
                self.assertEqual(padded.getpixel((1023, 799)), (0, 0, 255))
            restore_framing(root / 'working.png', root / 'export.png', geometry)
            with Image.open(root / 'export.png') as exported:
                self.assertEqual(exported.size, source.size)
                self.assertEqual(exported.tobytes(), source.tobytes())

    def test_large_photo_uniform_resize_and_original_size_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            Image.new('RGB', (4032, 3025), 'white').save(root / 'original.png')
            geometry = prepare_building(root / 'original.png', root / 'working.png')
            width, height = geometry['content_size']
            self.assertEqual(width, 1280)
            self.assertLessEqual(abs(height - width * 3025 / 4032), 1)
            self.assertTrue(all(size % 32 == 0 for size in geometry['model_size']))
            restore_framing(root / 'working.png', root / 'export.png', geometry)
            with Image.open(root / 'export.png') as exported:
                self.assertEqual(exported.size, (4032, 3025))

    def test_exif_orientation_is_respected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            exif = Image.Exif(); exif[274] = 6
            Image.new('RGB', (777, 1001), 'white').save(root / 'original.jpg', exif=exif)
            geometry = prepare_building(root / 'original.jpg', root / 'working.png')
            self.assertEqual(geometry['source_size'], [1001, 777])

    def test_changed_model_canvas_is_rejected_without_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            Image.new('RGB', (1001, 777), 'white').save(root / 'original.png')
            geometry = prepare_building(root / 'original.png', root / 'working.png')
            Image.new('RGB', (800, 1024), 'white').save(root / 'changed.png')
            with self.assertRaisesRegex(RuntimeError, 'canvas changed'):
                restore_framing(root / 'changed.png', root / 'export.png', geometry)
            self.assertFalse((root / 'export.png').exists())


class LegacyPipelineTests(unittest.TestCase):
    def test_design_handoff_and_catalogue_excluded_until_both_references_exist(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), multiple=True, automatic=True)
            pipeline.prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            graph_models = [graph['1']['inputs']['unet_name'] for graph in backend.session.graphs]
            self.assertEqual(graph_models, ['qwen_image_edit_2511_bf16.safetensors'] + ['qwen_image_2.1_int8_convrot.safetensors'] * 4)
            products = {f'studio_{digest(project / name)}.png' for name in
                        ('wood_reference_01.png', 'wood_reference_02.png', 'marble_reference_01.png', 'marble_reference_02.png')}
            for submitted in backend.session.uploads_at_submit[:3]:
                self.assertFalse(products.intersection(submitted))
            for option in (1, 2):
                reference = pipeline.model_image(f'reference_{option}.png')
                product_graph = backend.session.graphs[option + 2]
                self.assertEqual(product_graph['4']['inputs']['image'], f'studio_{digest(reference)}.png')
                self.assertTrue(products.issubset(backend.session.uploads_at_submit[option + 2]))
                self.assertEqual(pipeline.config['option_sources'][str(option)], f'reference_{option}')
                self.assertTrue((project / f'reference_{option}.png').exists())

    def test_second_reference_failure_does_not_start_product_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            backend.session.fail_ids.add('3')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                pipeline.prepare_options()
            first = digest(project / 'reference_1.png')
            self.assertFalse((project / 'option_1.png').exists())
            self.assertFalse((project / 'option_2.png').exists())
            self.assertNotIn(f'studio_{digest(project / "wood_reference.png")}.png', backend.session.uploads)
            backend.session.fail_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(digest(project / 'reference_1.png'), first)
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertTrue(pipeline.verified_option(1))

    def test_product_pass_exact_copy_rejected_without_regenerating_references(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            backend.session.copy_input_ids.add('4')
            with self.assertRaisesRegex(RuntimeError, 'exact copy of reference_1.png'):
                pipeline.prepare_options()
            self.assertFalse((project / 'option_1.png').exists())
            references = [digest(project / f'reference_{i}.png') for i in (1, 2)]
            backend.session.copy_input_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(references, [digest(project / f'reference_{i}.png') for i in (1, 2)])
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertTrue(pipeline.verified_option(1))

    def test_reference_exports_and_raw_download_recover_on_completed_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), size=(1001, 777))
            pipeline.prepare_options()
            expected = [digest(project / f'reference_{i}.png') for i in (1, 2)]
            (project / 'reference_1.png').write_bytes(b'corrupt')
            (project / 'reference_2.png').unlink()
            pipeline.model_image('reference_2.png').unlink()
            Pipeline(project, backend).prepare_options()
            self.assertEqual(expected, [digest(project / f'reference_{i}.png') for i in (1, 2)])
            self.assertEqual(len(backend.session.graphs), 5)

    def test_reference_designs_in_output_zip_and_required_for_new_projects(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            pipeline.prepare_options()
            archive = pipeline.make_video(1)
            with zipfile.ZipFile(archive) as zipped:
                for i in (1, 2):
                    self.assertEqual(zipped.read(f'project/reference_{i}.png'), (project / f'reference_{i}.png').read_bytes())
            (project / 'reference_2.png').unlink()
            with self.assertRaisesRegex(RuntimeError, 'reference_2.png'):
                package_project(project, 1)

    def seed_legacy_design(self, pipeline, option):
        if pipeline.config.get('image_pipeline') == REFERENCE_PIPELINE:
            pipeline.config.update(version=7, image_pipeline='2511-cleanup-qwen21-design')
            atomic_json(pipeline.project / 'project.json', pipeline.config)
        width, height = pipeline.config['working_size']
        graph = workflows.edit_graph('old-input.png', 'Saved legacy design prompt', option, width, height, f'old/design_{option}')
        pipeline.execute(graph, f'design_{option}.png')

    def test_exact_pixel_copy_is_rejected_and_explicit_retry_generates_new_design(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            backend.session.copy_input_ids.add('2')
            with self.assertRaisesRegex(RuntimeError, 'exact copy'):
                pipeline.prepare_options()
            self.assertFalse(pipeline.verified_option(1))
            self.assertFalse((project / 'option_1.png').exists())
            self.assertTrue((project / 'cleaned.png').is_file())
            state = json.loads((project / 'state/reference_1.json').read_text())
            self.assertEqual(state['status'], 'FAILED')
            with self.assertRaisesRegex(RuntimeError, 'retry-failed'):
                Pipeline(project, backend).prepare_options()
            backend.session.copy_input_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertTrue(pipeline.verified_option(1))
            self.assertTrue(pipeline.verified_option(2))

    def test_saved_legacy_design_jobs_resume_exactly_without_new_inference(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            pipeline.config['version'] = 6
            pipeline.config.pop('image_pipeline')
            atomic_json(project / 'project.json', pipeline.config)
            pipeline.execute(workflows.edit_graph('original.png', 'Old cleanup', 1, 192, 320, 'old/cleaned'), 'cleaned.png')
            for option in (1, 2):
                self.seed_legacy_design(pipeline, option)
                design = backend.upload(pipeline.model_image(f'design_{option}.png'))
                graph = workflows.product_graph(design, 'wood.png', 'marble.png', 'Old saved refinement prompt', option, 'old/final')
                # Reproduce the extra building-reference layout from the prior version.
                graph['12'] = workflows.node('LoadImage', image='original.png')
                graph['7']['inputs'].update({'images.image_2': ['12', 0], 'images.image_3': ['5', 0], 'images.image_4': ['6', 0]})
                pipeline.execute(graph, f'option_{option}.png')
            hashes = [digest(project / f'option_{option}.png') for option in (1, 2)]
            old_graphs = json.dumps(backend.session.graphs, sort_keys=True)
            with patch('studio.workflows.edit_graph', side_effect=AssertionError('no new 2511 job')), \
                 patch('studio.workflows.product_graph', side_effect=AssertionError('must reuse old graph')):
                Pipeline(project, backend).prepare_options()
            self.assertEqual(json.dumps(backend.session.graphs, sort_keys=True), old_graphs)
            self.assertEqual(len(backend.session.graphs), 5)
            self.assertEqual(hashes, [digest(project / f'option_{option}.png') for option in (1, 2)])
            self.assertTrue(pipeline.model_image('design_1.png').exists())
            self.assertTrue(pipeline.model_image('design_2.png').exists())

    def test_automatic_materials_saved_wired_into_both_options_and_never_rerolled(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), multiple=True, automatic=True)
            self.assertEqual(pipeline.config['product_selection']['mode'], 'automatic')
            selected = {kind: pipeline.config[kind] for kind in ('wood', 'marble')}
            self.assertTrue(all(len(products) >= 2 for products in selected.values()))
            with patch('studio.pipeline.random_product_options', side_effect=AssertionError('must reuse saved materials')):
                pipeline.prepare_options()
                for graph in backend.session.graphs[3:5]:
                    names = ('wood_reference_01.png', 'wood_reference_02.png', 'marble_reference_01.png', 'marble_reference_02.png')
                    for i, name in enumerate(names, 2):
                        ref = graph['7']['inputs'][f'images.image_{i}'][0]
                        self.assertEqual(graph[ref]['inputs']['image'], 'studio_' + digest(project / name) + '.png')
                Pipeline(project, backend).prepare_options()
                pipeline.make_video(1)
                pipeline.reset_video()
                pipeline.make_video(1)
            self.assertEqual(selected, {kind: Pipeline(project, backend).config[kind] for kind in selected})
            self.assertIn('Material selection: automatic', (project / 'project_summary.txt').read_text())
            self.assertEqual(len(backend.session.graphs), 7, 'only a second video is generated')

    def test_cli_new_project_skips_material_questions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, backend, _ = self.make_fixture(root, multiple=True, automatic=True)
            with patch('sys.argv', ['cli.py', '--image', str(root / 'building.png'), '--seed', '42', '--no-tunnel']), \
                 patch.dict(os.environ, {'DATA_DIR': str(root), 'MATERIAL_REPORTS': '0'}), \
                 patch('studio.pipeline.ROOT', root), \
                 patch('cli.ComfyClient', return_value=backend), \
                 patch.object(backend, 'preflight'), patch('cli.Preview') as preview, \
                 patch('cli.create_project', wraps=create_project) as create, \
                 patch('builtins.input', side_effect=['2', 'bakery', 'luxury', 'auto', 'matte', '0']) as question, \
                 patch('builtins.print'):
                preview.return_value.start.return_value = 'http://example.test/token/'
                main()
                self.assertEqual(question.call_count, 6, 'five design questions, then selection; no signage or dimensions')
                self.assertNotIn('wood', create.call_args.kwargs)
                self.assertNotIn('marble', create.call_args.kwargs)
                created = Path(create.call_args.args[0])
                config = json.loads((created / 'project.json').read_text())
                self.assertEqual(config['product_selection']['mode'], 'automatic')
                self.assertEqual(config['seed'], 42)
                self.assertEqual(len(backend.session.graphs), 5)
                preview.return_value.close.assert_called_once()

    def test_original_reference_exports_resume_and_intermediate_cleanup(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), size=(1001, 777))
            pipeline.prepare_options()
            original = 'studio_' + digest(project / 'working.png') + '.png'
            self.assertEqual(backend.session.graphs[0]['4']['inputs']['image'], original)
            cleaned = 'studio_' + digest(pipeline.model_image('cleaned.png')) + '.png'
            for graph in backend.session.graphs[1:3]:
                self.assertEqual(graph['4']['inputs']['image'], cleaned)
                self.assertEqual(graph['1']['inputs']['unet_name'], 'qwen_image_2.1_int8_convrot.safetensors')
                self.assertNotIn(original, [n['inputs'].get('image') for n in graph.values()])
            self.assertFalse(list((project / 'state').glob('design_*')))
            for name in ('cleaned', 'reference_1', 'reference_2', 'option_1', 'option_2'):
                with Image.open(project / f'{name}.png') as exported:
                    self.assertEqual(exported.size, (1001, 777))
                with Image.open(pipeline.model_image(f'{name}.png')) as raw:
                    self.assertEqual(raw.size, (1024, 800))
            for i in (1, 2):
                self.assertTrue(pipeline.verified_option(i))
                self.assertFalse((project / f'design_{i}.png').exists())
                self.assertFalse(pipeline.model_image(f'design_{i}.png').exists())
            expected = digest(project / 'option_1.png')
            (project / 'option_1.png').write_bytes(b'corrupt export')
            (project / 'option_2.png').unlink()
            Pipeline(project, backend).prepare_options()
            self.assertEqual(digest(project / 'option_1.png'), expected)
            self.assertTrue(pipeline.verified_option(2))
            self.assertEqual(len(backend.session.graphs), 5)
            archive = pipeline.make_video(1)
            with zipfile.ZipFile(archive) as zipped:
                self.assertFalse(any('/model/' in name or 'working.png' in name for name in zipped.namelist()))
                with Image.open(io.BytesIO(zipped.read('project/option_1.png'))) as exported:
                    self.assertEqual(exported.size, (1001, 777))

    def test_failed_export_retains_cleanup_and_recovers_without_regeneration(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), size=(1001, 777))
            def export(raw, destination, geometry):
                if destination.name == 'option_1.png':
                    raise RuntimeError('export failed')
                return restore_framing(raw, destination, geometry)
            with patch('studio.pipeline.restore_framing', side_effect=export):
                with self.assertRaisesRegex(RuntimeError, 'export failed'):
                    pipeline.prepare_options()
            self.assertFalse(pipeline.verified_option(1))
            self.assertTrue((project / 'cleaned.png').exists())
            self.assertTrue(pipeline.model_image('option_1.png').exists())
            Pipeline(project, backend).prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            self.assertFalse(pipeline.model_image('design_1.png').exists())

    def test_new_project_rejects_sixteen_products_before_writing(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            woods = [{'id': f'W{i}', 'path': 'unused.png'} for i in range(12)]
            marbles = [{'id': f'M{i}', 'path': 'unused.png'} for i in range(4)]
            with self.assertRaisesRegex(ValueError, 'at most 15'):
                create_project(root / 'project', root / 'missing.png', 'residential', 'minimal', woods, marbles)
            self.assertFalse((root / 'project').exists())

    def test_resuming_completed_images_keeps_saved_graphs_without_regeneration(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            pipeline.prepare_options()
            saved = [digest(project / f'option_{i}.png') for i in (1, 2)]
            with patch('studio.prompts.design_prompt', side_effect=AssertionError('must use saved job')), \
                 patch('studio.prompts.product_prompt', side_effect=AssertionError('must use saved job')):
                Pipeline(project, backend).prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            self.assertEqual(saved, [digest(project / f'option_{i}.png') for i in (1, 2)])

    def test_random_seed_resolved_once_and_saved_with_questionnaire(self):
        with tempfile.TemporaryDirectory() as temp:
            with patch('studio.settings.secrets.randbelow', return_value=9876) as random_seed:
                project, backend, pipeline = self.make_fixture(Path(temp))
                pipeline.prepare_options()
                pipeline = Pipeline(project, backend)
                pipeline.prepare_options()
                pipeline.make_video(1)
                random_seed.assert_called_once_with(SEED_LIMIT)
            config = json.loads((project / 'project.json').read_text())
            self.assertEqual(config['requested_seed'], -1)
            self.assertEqual(config['seed'], 9876)
            self.assertEqual(config['business_name'], 'ALEX')
            self.assertEqual(config['subtype'], 'general-shop')
            graphs = backend.session.graphs
            self.assertEqual(graphs[0]['11']['inputs']['seed'], 9876)
            self.assertEqual([g['9']['inputs']['seed'] for g in graphs[1:3]], [9877, 9878])
            self.assertEqual([g['9']['inputs']['seed'] for g in graphs[3:5]], [9977, 9978])
            self.assertIn('Seed: 9876 (requested: -1)', (project / 'project_summary.txt').read_text())
            for graph in graphs[1:3]:
                self.assertIn('Plain signboard text: "ALEX"', graph['7']['inputs']['prompt'])

    def test_questionnaire_selection_reaches_design_workflow(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'building.png').write_bytes(png('white'))
            (root / 'wood.png').write_bytes(png('brown'))
            (root / 'marble.png').write_bytes(png('gray'))
            wood = {'id': 'W01', 'name': 'Wood', 'path': 'wood.png'}
            marble = {'id': 'M01', 'name': 'Marble', 'path': 'marble.png'}
            with patch('studio.pipeline.ROOT', root):
                project = create_project(root / 'project', root / 'building.png', 'commercial', 'tropical', wood, marble,
                                         seed=12, subtype='cafe', business_name='ALEX Coffee', palette='coastal', finish='gloss')
            backend = ComfyClient(); backend.session = FakeComfySession()
            pipeline = Pipeline(project, backend)
            pipeline.prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            for graph in backend.session.graphs[1:3]:
                positive = graph['7']['inputs']['prompt']
                self.assertIn('Cozy coffeehouse finishes', positive)
                self.assertIn('chalk white and soft blue', positive)
                self.assertIn('matte walls and glossy accent panels', positive)
                self.assertIn('"ALEX Coffee"', positive)
                self.assertIn('Tropical', positive)
                self.assertIn('generic wood and stone accents', positive)
                self.assertNotIn('<image2>', positive)
            for graph in backend.session.graphs[3:5]:
                self.assertIn('Replace only wood and stone finishes', graph['7']['inputs']['prompt'])
                self.assertIn('matte/gloss finish', graph['7']['inputs']['prompt'])
            self.assertEqual(pipeline.config['seed'], 12)
            self.assertEqual(pipeline.config['subtype'], 'cafe')
            self.assertEqual(pipeline.config['palette'], 'coastal')
            self.assertEqual(pipeline.config['resolved_palette'], 'coastal')
            self.assertEqual(pipeline.config['finish'], 'gloss')
            pipeline.make_video(1)
            self.assertIn('Paint palette: coastal', (project / 'project_summary.txt').read_text())
            self.assertIn('Finish: gloss', (project / 'project_summary.txt').read_text())

    def test_entire_sequence_resume_selection_and_zip(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, color in [('building', 'white'), ('wood', 'brown'), ('marble', 'gray')]:
                (root / (name + '.png')).write_bytes(png(color))
            wood = {'id': 'W11', 'name': 'Test wood', 'path': 'wood.png'}
            marble = {'id': 'M03', 'name': 'Test marble', 'path': 'marble.png'}
            with patch('studio.pipeline.ROOT', root):
                project = create_project(root / 'project', root / 'building.png', 'residential', 'warm-modern', wood, marble)
            backend = ComfyClient()
            backend.session = FakeComfySession()
            pipeline = Pipeline(project, backend)
            pipeline.prepare_options()
            self.assertEqual(len(backend.session.graphs), 5)
            clean_name = 'studio_' + digest(pipeline.model_image('cleaned.png')) + '.png'
            for design in backend.session.graphs[1:3]:
                self.assertEqual(design['4']['inputs']['image'], clean_name)
            for option in (1, 2):
                self.assertFalse((project / f'design_{option}.png').exists())
                self.assertFalse((project / 'state' / f'design_{option}.json').exists())
                self.assertTrue(pipeline.verified_option(option))
            views = list(backend.session.views)
            pipeline.prepare_options()
            self.assertEqual(len(backend.session.graphs), 5, 'resume must not resubmit completed stages')
            self.assertEqual(backend.session.views, views, 'resume must not re-download deleted intermediates')
            archive = pipeline.make_video(2)
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertEqual((project / 'selected.png').read_bytes(), (project / 'option_2.png').read_bytes())
            self.assertEqual(backend.session.graphs[-1]['244']['inputs']['image'], 'studio_' + digest(project / 'option_2.png') + '.png')
            (project / '.env').write_text('secret')
            archive = package_project(project, 2)
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
                self.assertEqual(len(names), 12)
                self.assertIn("project/generation_details.json", names)
                self.assertFalse(any('design_' in n for n in names))
                self.assertFalse(any('.env' in n or 'project.json' in n or 'log' in n or 'state' in n for n in names))
                self.assertIsNone(z.testzip())
            with self.assertRaises(ValueError):
                pipeline.make_video(1)

    def make_fixture(self, root, multiple=False, size=(192, 320), automatic=False):
        for name, color in [('building', 'white'), ('wood', 'brown'), ('marble', 'gray'), ('wood2', 'tan'), ('marble2', 'black')]:
            (root / (name + '.png')).write_bytes(png(color, size if name == 'building' else (192, 320)))
        woods = [{'id': 'W01', 'name': 'Wood one', 'path': 'wood.png'}]
        marbles = [{'id': 'M01', 'name': 'Marble one', 'path': 'marble.png'}]
        if multiple:
            woods.append({'id': 'W02', 'name': 'Wood two', 'path': 'wood2.png'})
            marbles.append({'id': 'M02', 'name': 'Marble two', 'path': 'marble2.png'})
        if automatic:
            atomic_json(root / 'products/catalog.json', {'wood': woods, 'marble': marbles})
        with patch('studio.pipeline.ROOT', root):
            project = create_project(root / 'projects' / 'project', root / 'building.png', 'commercial', 'retail',
                                     None if automatic else woods, None if automatic else marbles)
        backend = ComfyClient(data_dir=root)
        backend.session = FakeComfySession()
        return project, backend, Pipeline(project, backend)

    def test_multiple_products_flow_into_both_options_and_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp), multiple=True)
            pipeline.prepare_options()
            for graph in backend.session.graphs[3:5]:
                for i, name in enumerate(('wood_reference_01.png', 'wood_reference_02.png',
                                          'marble_reference_01.png', 'marble_reference_02.png'), 2):
                    ref = graph['7']['inputs'][f'images.image_{i}'][0]
                    self.assertEqual(graph[ref]['inputs']['image'], 'studio_' + digest(project / name) + '.png')
            pipeline.set_video_settings(15, 'up-down')
            archive = pipeline.make_video(1)
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(len(z.namelist()), 14)
                self.assertTrue(any('wood_reference_02.png' in n for n in z.namelist()))
                self.assertFalse(any('design_' in n for n in z.namelist()))
            self.assertIn('Wood one, Wood two', (project / 'project_summary.txt').read_text())
            self.assertIn('240 frames at 16 fps (15 seconds), up-down', (project / 'project_summary.txt').read_text())

    def test_failed_second_design_retains_cleanup_and_resume_skips_first(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            backend.session.fail_ids.add('5')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                pipeline.prepare_options()
            self.assertFalse((project / 'design_1.png').exists())
            self.assertTrue((project / 'option_1.png').exists())
            self.assertTrue((project / 'cleaned.png').exists())
            backend.session.fail_ids.clear()
            Pipeline(project, backend, retry_failed=True).prepare_options()
            self.assertEqual(len(backend.session.graphs), 6)
            self.assertFalse((project / 'design_2.png').exists())

    def test_designs_stay_saved_even_after_final_verification_and_resume(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            self.seed_legacy_design(pipeline, 1)
            self.seed_legacy_design(pipeline, 2)
            with patch.object(pipeline, 'discard_design', return_value=False):
                pipeline.prepare_options()
            final = project / 'option_1.png'
            original = final.read_bytes()
            final.write_bytes(b'corrupt')
            self.assertFalse(pipeline.discard_design(1))
            self.assertTrue((project / 'design_1.png').exists())
            final.write_bytes(original)
            self.assertFalse(pipeline.discard_design(1))
            self.assertTrue((project / 'design_1.png').exists())
            Pipeline(project, backend).prepare_options()
            self.assertTrue((project / 'design_2.png').exists())
            self.assertEqual(len(backend.session.graphs), 5)

    def test_pipeline_keeps_original_design_and_comfy_copies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project, backend, pipeline = self.make_fixture(root)
            self.seed_legacy_design(pipeline, 1)
            self.seed_legacy_design(pipeline, 2)
            with patch.object(pipeline, 'discard_design', return_value=False):
                pipeline.prepare_options()
            folder = root / 'comfy-output/studio/project'
            folder.mkdir(parents=True)
            inputs = root / 'input'; inputs.mkdir()
            design = pipeline.model_image('design_1.png').read_bytes()
            owned = folder / 'design_1_00001_.png'; owned.write_bytes(design)
            uploaded = inputs / ('studio_' + digest(owned) + '.png'); uploaded.write_bytes(design)
            preserved = [folder / 'cleaned_00001_.png', folder / 'option_1_00001_.png', folder / 'design_1_00002_.png']
            for path in preserved:
                path.write_bytes(png('blue'))
            pipeline.discard_design(1)
            self.assertTrue(owned.exists())
            self.assertTrue(uploaded.exists())
            self.assertTrue(all(p.exists() for p in preserved))

    def test_new_video_preserves_images_and_previous_video(self):
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            pipeline.prepare_options()
            pipeline.make_video(1)
            hashes = [digest(project / f'option_{i}.png') for i in (1, 2)]
            pipeline.reset_video()
            self.assertTrue(list((project / 'previous_videos').glob('*/showcase.mp4')))
            self.assertFalse((project / 'deliverables.zip').exists())
            pipeline.set_video_settings(9, 'curve-rise')
            pipeline.prepare_options()
            pipeline.make_video(1)
            self.assertEqual(len(backend.session.graphs), 7, 'only the video is regenerated')
            self.assertEqual(hashes, [digest(project / f'option_{i}.png') for i in (1, 2)])
            self.assertEqual(backend.session.graphs[-1]['studio_video_trim']['inputs']['length'], 144)

    def test_legacy_single_product_project_and_video_resume_unchanged(self):
        from wan.handler import build_workflow
        with tempfile.TemporaryDirectory() as temp:
            project, backend, pipeline = self.make_fixture(Path(temp))
            for kind in ('wood', 'marble'):
                pipeline.config[kind] = pipeline.config[kind][0]
            for key in ('version', 'subtype', 'business_name', 'requested_seed', 'palette', 'resolved_palette', 'finish', 'facade_balance', 'geometry', 'product_selection', 'image_pipeline'):
                pipeline.config.pop(key, None)
            atomic_json(project / 'project.json', pipeline.config)
            with patch.object(pipeline, 'discard_design', return_value=False):
                pipeline.prepare_options()
            graph = build_workflow({'prompt': prompts.VIDEO, 'negative_prompt': prompts.NEGATIVE,
                                    'width': 192, 'height': 320, 'seed': 42, 'steps': 10, 'cfg': 2,
                                    'length': 49, 'context_overlap': 24, 'fps': 16, 'lora_pairs': []}, 'selected', None, 'old')
            pipeline.execute(graph, 'showcase.mp4', video=True)
            pipeline = Pipeline(project, backend)
            pipeline.prepare_options()
            pipeline.make_video(1)
            self.assertEqual(len(backend.session.graphs), 4)
            self.assertIn('49 frames at 16 fps', (project / 'project_summary.txt').read_text())
            self.assertFalse((project / 'design_1.png').exists())

    def test_known_prompt_resumes_without_post(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            backend = ComfyClient()
            backend.session = FakeComfySession()
            graph = workflows.edit_graph('x', 'test', 1, 192, 320, 'check')
            result = root / 'x.png'; state = root / 'state.json'
            backend.execute(graph, result, state)
            result.unlink()
            backend.execute(graph, result, state)
            self.assertEqual(len(backend.session.graphs), 1)
            self.assertTrue(result.is_file())

    def test_failed_stage_needs_explicit_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            backend = ComfyClient(); backend.session = FakeComfySession(); backend.session.fail = True
            graph = workflows.edit_graph('x', 'test', 1, 192, 320, 'check')
            with self.assertRaisesRegex(RuntimeError, 'execution failed'):
                backend.execute(graph, root / 'x.png', root / 'state.json')
            with self.assertRaisesRegex(RuntimeError, 'retry-failed'):
                backend.execute(graph, root / 'x.png', root / 'state.json')
            self.assertEqual(len(backend.session.graphs), 1)
            backend.session.fail = False
            backend.execute(graph, root / 'x.png', root / 'state.json', retry_failed=True)
            self.assertEqual(len(backend.session.graphs), 2)

    def test_fingerprint_rejects_changed_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            backend = ComfyClient(); backend.session = FakeComfySession()
            graph = workflows.edit_graph('x', 'test', 1, 192, 320, 'check')
            backend.execute(graph, root / 'x.png', root / 'state.json')
            graph['11']['inputs']['seed'] = 7
            with self.assertRaisesRegex(RuntimeError, 'settings differ'):
                backend.execute(graph, root / 'x.png', root / 'state.json')

    def test_timeout_interrupts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            backend = ComfyClient(); backend.session = FakeComfySession()
            with patch.object(backend, 'wait', side_effect=TimeoutError()), patch.object(backend, 'interrupt') as stop:
                with self.assertRaises(TimeoutError):
                    backend.execute(workflows.edit_graph('x', 't', 1, 192, 320, 'x'), root / 'x.png', root / 'state.json')
                stop.assert_called_once_with('1')
            self.assertEqual(json.loads((root / 'state.json').read_text())['status'], 'FAILED')

    def test_lock_prevents_parallel_sessions(self):
        with tempfile.TemporaryDirectory() as temp:
            with gpu_lock(temp):
                with self.assertRaises(RuntimeError):
                    with gpu_lock(temp):
                        pass


class FakeSocket:
    def __init__(self, path):
        self.input = io.BytesIO(f'GET {path} HTTP/1.0\r\nHost: localhost\r\n\r\n'.encode())
        self.output = bytearray()
    def makefile(self, *args, **kwargs):
        return self.input
    def sendall(self, data):
        self.output.extend(data)


class QuestionnaireTests(unittest.TestCase):
    def test_palette_and_finish_choices_are_saved_in_preferences(self):
        with patch('builtins.input', side_effect=['1', 'villa', 'dark-luxury', 'warm-neutral', 'gloss', '']), patch('builtins.print'):
            prefs = ask_design_preferences()
        self.assertEqual(prefs['palette'], 'warm-neutral')
        self.assertEqual(prefs['finish'], 'gloss')
        prompt = prompts.design_prompt(option=1, **prefs)
        self.assertIn('warm ivory, sand and greige', prompt)
        self.assertIn('matte walls and glossy accent panels', prompt)

    def test_commercial_branch_has_no_default_brand_name(self):
        with patch('builtins.input', side_effect=['2', '3', 'dark-luxury', '', '', '']), patch('builtins.print'):
            prefs = ask_design_preferences()
        self.assertEqual(prefs, {'building_type': 'commercial', 'subtype': 'bakery',
                                'theme': 'dark-luxury', 'business_name': '', 'palette': 'auto', 'finish': 'auto'})

    def test_residential_branch_without_shop_sign(self):
        with patch('builtins.input', side_effect=['1', 'villa', 'tropical', '', '', '']), patch('builtins.print'):
            prefs = ask_design_preferences()
        self.assertEqual(prefs['subtype'], 'villa')
        self.assertEqual(prefs['business_name'], '')
        self.assertNotIn('signboard', prompts.design_prompt(option=1, **prefs))

    def test_new_cli_does_not_ask_for_or_add_nameplate(self):
        with patch('builtins.input', side_effect=['1', 'house', 'minimal', '', '']), patch('builtins.print'):
            prefs = ask_design_preferences()
        prompt = prompts.design_prompt(option=1, **prefs)
        self.assertNotIn('Entrance nameplate:', prompt)
        self.assertNotIn('logo panel', prompt)

    def test_seed_default_fixed_random_and_bounds(self):
        with patch('sys.argv', ['cli.py']):
            self.assertEqual(parse_args().seed, -1)
        with patch('sys.argv', ['cli.py', '--seed', '42']):
            self.assertEqual(parse_args().seed, 42)
        with patch('studio.settings.secrets.randbelow', side_effect=[0, SEED_LIMIT - 1]) as random_seed:
            self.assertEqual(resolve_seed(-1), 0)
            self.assertEqual(resolve_seed(-1), SEED_LIMIT - 1)
            self.assertEqual(resolve_seed(42), 42)
            self.assertEqual(random_seed.call_count, 2)
        self.assertLess(resolve_seed(SEED_LIMIT - 1) + 102, 2**63)
        for seed in (-2, SEED_LIMIT, 1.5, True):
            with self.assertRaises(ValueError):
                validate_seed(seed)


class PreviewTests(unittest.TestCase):
    def test_token_required_and_only_output_files_served(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'option_1.png').write_bytes(png('red'))
            (root / 'project.json').write_text('{"private":"path"}')
            (root / 'design_1.png').write_bytes(png('blue'))
            (root / 'reference_1.png').write_bytes(png('green'))
            (root / 'wood_reference_02.png').write_bytes(png('brown'))
            handler = make_handler(root, 'secret-token')
            for path, code in [('/', 404), ('/wrong/option_1.png', 404), ('/secret-token/', 200),
                               ('/secret-token/option_1.png', 200), ('/secret-token/project.json', 404),
                               ('/secret-token/design_1.png', 404), ('/secret-token/wood_reference_02.png', 200),
                               ('/secret-token/reference_1.png', 200), ('/secret-token/model/reference_1.png', 404),
                               ('/secret-token/../project.json', 404), ('/secret-token/%2e%2e/project.json', 404)]:
                socket = FakeSocket(path)
                handler(socket, ('127.0.0.1', 1234), object())
                self.assertIn(f' {code} '.encode(), socket.output.split(b'\r\n')[0])

    def test_missing_artifacts_are_not_packaged(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(RuntimeError, 'unfinished'):
                package_project(temp, 1)


if __name__ == '__main__':
    unittest.main()
