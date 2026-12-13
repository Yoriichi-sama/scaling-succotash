import json
import os
from unittest.mock import patch
import requests
from studio.pipeline import Pipeline,create_project
from studio.storage import digest
from studio.webapp import package_images
from studio.prompts_v18 import complete_design_prompt
from fixtures_v18 import V18Fixture


class BatchDesignTests(V18Fixture):
    def setUp(self):
        super().setUp()
        with patch.dict(os.environ,{'STUDIO_GENERATION_MODE':'direct','STUDIO_DESIGN_BATCH_SIZE':'2','QWEN2511_DESIGN_STEPS':'80'}):
            self.project=create_project(self.root/'projects/batch',self.root/'building.png','commercial','modern',seed=100)
        # Compatibility fixture: a saved V20 paired project, not a newly configured round.
        path=self.project/'project.json'
        cfg=json.loads(path.read_text())
        cfg.update(design_batch_size=2,design_batch_prompt=complete_design_prompt(cfg))
        cfg['sampling']['material_steps']=70
        path.write_text(json.dumps(cfg))
        self.pipeline=Pipeline(self.project,self.backend)

    def test_one_batch_submission_two_separate_designs_materials_and_resume(self):
        self.pipeline.prepare_options()
        graphs=self.backend.session.graphs
        self.assertEqual(len(graphs),4) # cleanup, one 2-image design batch, material A, material B
        batch=graphs[1]
        self.assertEqual(batch['design_batch']['inputs']['amount'],2)
        self.assertEqual(batch['11']['inputs']['steps'],80)
        self.assertEqual(batch['1']['inputs']['precision'],'bf16')
        self.assertEqual(batch['studio_stage_input']['inputs']['latent'],['design_batch',0])
        self.assertEqual(batch['design_batch']['inputs']['samples'],['8',0])
        self.assertEqual([g['9']['inputs']['steps'] for g in graphs[2:]],[70,70])
        self.assertNotEqual(digest(self.project/'design_1.png'),digest(self.project/'design_2.png'))
        for i in (1,2):
            state=json.loads((self.project/f'state/design_{i}.json').read_text())
            self.assertEqual(state['prompt_id'],'2')
            self.assertEqual(state['batch_index'],i-1)
        self.review.assert_not_called()
        self.pipeline.prepare_options()
        self.assertEqual(len(graphs),4)
        self.assertTrue(package_images(self.project).exists())

    def test_second_download_failure_recovers_same_batch_without_resampling(self):
        original=self.backend.session.request
        def fail_second(method,url,**kwargs):
            if url.endswith('/view') and kwargs.get('params',{}).get('filename','').endswith('-batch1.png'):
                raise requests.ConnectionError('simulated interrupted second image download')
            return original(method,url,**kwargs)
        with patch.object(self.backend.session,'request',side_effect=fail_second):
            with self.assertRaises(requests.ConnectionError):self.pipeline.prepare_options()
        self.assertEqual(len(self.backend.session.graphs),2)
        Pipeline(self.project,self.backend).prepare_options()
        self.assertEqual(len(self.backend.session.graphs),4)
        self.assertTrue((self.project/'option_2.png').is_file())

    def test_batch_failure_explicit_retry_uses_new_seed(self):
        self.backend.session.fail_ids.add('2')
        with self.assertRaises(RuntimeError):self.pipeline.prepare_options()
        seed=self.backend.session.graphs[1]['11']['inputs']['seed']
        self.backend.session.fail_ids.clear()
        Pipeline(self.project,self.backend,retry_failed=True).prepare_options()
        self.assertEqual(len(self.backend.session.graphs),5)
        self.assertNotEqual(seed,self.backend.session.graphs[2]['11']['inputs']['seed'])

    def test_commercial_brief_completes_bays_without_freezing_unfinished_openings(self):
        text=complete_design_prompt(self.pipeline.config)
        self.assertIn('not just cladding',text)
        self.assertIn('storefront glazing',text)
        self.assertIn('columns, beams, slabs and camera angle',text)
        self.assertNotIn('opening sizes',text)
        self.assertNotIn('nonstructural detailing only',text)

    def test_missing_second_output_is_reported_and_recovered_without_copying_first(self):
        original=self.backend.json
        def missing(method,route,**kwargs):
            result=original(method,route,**kwargs)
            if route=='/history/2':
                result['2']['outputs']['save']['images']=result['2']['outputs']['save']['images'][:1]
            return result
        with patch.object(self.backend,'json',side_effect=missing):
            with self.assertRaisesRegex(RuntimeError,'Expected 2 separate batch outputs'):self.pipeline.prepare_options()
        self.assertFalse((self.project/'design_2.png').exists())
        self.assertFalse((self.project/'option_1.png').exists())
        Pipeline(self.project,self.backend).prepare_options()
        self.assertEqual(len(self.backend.session.graphs),4)
        self.assertNotEqual(digest(self.project/'design_1.png'),digest(self.project/'design_2.png'))
