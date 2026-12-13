import json
import os
from unittest.mock import patch
from studio import direct_materials, workflows
from studio.pipeline import Pipeline, create_project
from studio.storage import digest
from fixtures_v18 import V18Fixture


class DirectMaterialsTests(V18Fixture):
    def setUp(self):
        super().setUp()
        self.catalog['acp'] = []
        for i in range(4):
            name = f'acp_{i}.png'
            (self.root / name).write_bytes((self.root / f'wood_{i % 3}.png').read_bytes())
            self.catalog['acp'].append({'id': name, 'name': name, 'path': name})
        (self.root / 'products/catalog.json').write_text(json.dumps(self.catalog))
        with patch.dict(os.environ,{'STUDIO_GENERATION_MODE':'direct','STUDIO_DESIGN_BATCH_SIZE':'2','QWEN2511_DESIGN_STEPS':'70'}):
            self.project=create_project(self.root/'projects/direct',self.root/'building.png','residential','modern',seed=43)
        self.pipeline=Pipeline(self.project,self.backend)

    def test_five_runs_precisions_all_material_references_and_no_review(self):
        with patch('studio.v18.invoke',side_effect=AssertionError('No localization')), patch('studio.v18.assess_many',side_effect=AssertionError('No review')):
            self.pipeline.prepare_options()
        graphs=self.backend.session.graphs
        self.assertEqual(len(graphs),5)
        self.assertNotEqual(graphs[1]['11']['inputs']['seed'],graphs[2]['11']['inputs']['seed'])
        self.assertNotEqual(graphs[1]['6']['inputs']['prompt'],graphs[2]['6']['inputs']['prompt'])
        self.assertTrue(all('design_batch' not in g for g in graphs))
        self.assertEqual([g['1']['inputs']['precision'] for g in graphs],['bf16','bf16','bf16','bf16','bf16'])
        self.assertEqual([g['11']['inputs']['steps'] for g in graphs[:3]],[25,70,70])
        for option, graph in enumerate(graphs[3:], 1):
            self.assertEqual(graph['9']['inputs']['steps'],45)
            self.assertEqual(graph['9']['inputs']['cfg'],1)
            self.assertEqual(graph['8']['inputs']['device'],'off')
            self.assertEqual(len([n for n in graph.values() if n['class_type']=='LoadImage']),6)
            rows = self.pipeline.config['direct_material_options'][str(option)]
            for i, row in enumerate(rows, 2):
                node_id = graph['7']['inputs'][f'images.image_{i}'][0]
                image = 'studio_' + digest(self.project / row['reference']) + '.png'
                self.assertEqual(graph[node_id]['inputs']['image'], image)
                self.assertIn(f'Image {i}: {row["role"]}', graph['7']['inputs']['prompt'])
            self.assertEqual(graph['studio_stage_input']['inputs']['latent'],['7',2])
        self.review.assert_not_called()
        self.assertFalse(self.pipeline.config['automatic_material_reports'])
        self.assertTrue(all(self.pipeline.verified_option(i) for i in (1,2)))
        self.pipeline.prepare_options()
        self.assertEqual(len(self.backend.session.graphs),5)

    def test_material_selection_is_persisted_and_uses_one_marble(self):
        rows=direct_materials.material_selection(self.pipeline,1)
        self.assertEqual([r['family'] for r in rows], ['wood', 'wood', 'acp', 'acp', 'marble'])
        self.assertEqual(len({r['id'] for r in rows}), 5)
        second = direct_materials.material_selection(self.pipeline, 2)
        self.assertNotEqual(rows[-1]['id'], second[-1]['id'])
        other=Pipeline(self.project,self.backend)
        self.assertEqual(direct_materials.material_selection(other,1),rows)
        self.assertIn('Image 2:',direct_materials.material_prompt(rows))

    def test_material_failure_does_not_copy_base_or_repeat_designs(self):
        self.backend.session.fail_ids.add('4')
        with self.assertRaises(RuntimeError):self.pipeline.prepare_options()
        self.assertFalse((self.project/'option_1.png').exists())
        self.backend.session.fail_ids.clear()
        Pipeline(self.project,self.backend,retry_failed=True).prepare_options()
        self.assertEqual(len(self.backend.session.graphs),6)
        self.assertTrue((self.project/'option_2.png').exists())

    def test_flagged_old_image_can_start_video_without_review(self):
        self.pipeline.prepare_options()
        self.pipeline.config['blocked_designs']={'1':{'geometry_preserved':False}}
        self.pipeline.config.pop('video_pipeline',None)
        with patch('studio.v18.video_size',side_effect=RuntimeError('video stage reached')):
            with self.assertRaisesRegex(RuntimeError,'video stage reached'):self.pipeline.make_video(1)

    def test_web_finishes_without_reports_and_video_works_without_gate(self):
        import zipfile
        from studio.webapp import StudioManager
        cfg=json.loads((self.project/'project.json').read_text());cfg.pop('video_pipeline',None)
        (self.project/'project.json').write_text(json.dumps(cfg))
        manager=StudioManager(self.root,backend_factory=lambda:self.backend)
        with patch('studio.webapp.ensure_reports',side_effect=AssertionError('No automatic analysis')):
            manager._start(self.project,'images')
            manager.worker.join(10)
        snapshot=manager.snapshot(self.project.name)
        self.assertEqual(snapshot['status'],'complete',snapshot)
        self.assertTrue(snapshot['images_ready'])
        self.assertTrue(snapshot['reports_enabled'])
        self.assertEqual(snapshot['blocked_designs'],[])
        def fake_process(root,progress):
            for name in ('showcase_reverse.mp4','showcase_combined.mp4'):(root/name).write_bytes(b'fake-video')
            return root/'showcase_combined.mp4'
        with patch('studio.video_processing.process',side_effect=fake_process), patch('studio.webapp.ensure_reports',side_effect=AssertionError('No automatic analysis')):
            manager.video(self.project.name,{'option':2,'seconds':7,'movement':'forward-reverse'})
            manager.worker.join(10)
        snapshot=manager.snapshot(self.project.name)
        self.assertEqual(snapshot['status'],'complete',snapshot)
        self.assertEqual(len(self.backend.session.graphs),6)
        self.assertEqual(digest(self.project/'selected_final.png'),digest(self.project/'option_2.png'))
        with zipfile.ZipFile(self.project/'deliverables.zip') as z:
            info=json.loads(z.read('direct/project_information.json'))
            self.assertEqual(info['version'],21)
            self.assertEqual(info['options']['2']['review'],'disabled')
            self.assertIn('direct/showcase_combined.mp4',z.namelist())
            details = json.loads(z.read('direct/generation_details.json'))
            for option in ('1', '2'):
                rows = cfg['direct_material_options'][option]
                self.assertEqual([r['product_id'] for r in info['options'][option]['requested_products']],
                                 [r['id'] for r in rows])
                self.assertEqual(details['stages']['option_' + option]['reference_order'][1:],
                                 [r['name'] for r in rows])
