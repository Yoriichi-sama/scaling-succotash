import base64
import io
import json
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import requests
from studio import prompts
from studio.comfy import ComfyClient
from studio.pipeline import Pipeline
from studio.storage import atomic_json, digest
from studio.webapp import StudioManager, make_handler, decode_upload, MAX_IMAGE
from test_pipeline import FakeComfySession, png


class WebTests(unittest.TestCase):
    def setUp(self):
        from studio.settings import CREATIVE_PIPELINE
        mode = patch('studio.pipeline.DEFAULT_PIPELINE', CREATIVE_PIPELINE)
        mode.start()
        self.addCleanup(mode.stop)
        self.report_env = patch.dict('os.environ', {'MATERIAL_REPORTS':'0'})
        self.report_env.start()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        catalog = {}
        for kind, channel in [('wood', 0), ('marble', 1)]:
            catalog[kind] = []
            for i in range(4):
                name = f'{kind}_{i}.png'
                color = [20, 20, 20]; color[channel] = 50 + i * 40
                (self.root / name).write_bytes(png(tuple(color), (128, 128)))
                catalog[kind].append({'id': kind+str(i), 'name': kind+str(i), 'path': name})
        atomic_json(self.root / 'products/catalog.json', catalog)
        self.catalog_patch = patch('studio.pipeline.ROOT', self.root)
        self.catalog_patch.start()
        self.backend = ComfyClient(data_dir=self.root)
        self.backend.session = FakeComfySession()
        self.backend.preflight = lambda classes: None
        self.manager = StudioManager(self.root, backend_factory=lambda: self.backend)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.manager, 'test-owner-token'))
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/test-owner-token/'

    def tearDown(self):
        if self.manager.worker:
            self.manager.worker.join(10)
        self.server.shutdown(); self.server.server_close()
        self.catalog_patch.stop(); self.temp.cleanup()
        self.report_env.stop()

    def post(self, path, data, **kwargs):
        headers = {'X-Studio-Request': '1', **kwargs.pop('headers', {})}
        return requests.post(self.url + path, json=data, headers=headers, timeout=10, **kwargs)

    def payload(self):
        return {'image': base64.b64encode(png('white', (200, 180))).decode(),
                'preferences': {'building_type':'commercial', 'subtype':'bakery', 'theme':'minimal',
                                'business_name':'ALEX', 'palette':'auto', 'finish':'auto', 'seed':42}}

    def create(self):
        response = self.post('api/projects', self.payload())
        self.assertEqual(response.status_code, 201, response.text)
        identity = response.json()['id']
        self.manager.worker.join(10)
        return identity

    def test_near_copy_result_is_kept_but_warned_and_diagnostics_exported(self):
        self.backend.session.near_copy_input_ids.add('4')
        identity = self.create()
        project = self.manager.project(identity)
        status = requests.get(self.url+f'api/projects/{identity}').json()
        self.assertTrue(status['images_ready'])
        self.assertIn('Very little changed', status['material_warnings']['1'])
        self.assertEqual(status['material_warnings']['2'], '')
        self.assertIn('design_1.png', status['files'])
        with zipfile.ZipFile(project/'images.zip') as archive:
            details = json.loads(archive.read(f'{identity}/generation_details.json'))
            stage = details['stages']['option_1']
            self.assertEqual(stage['material_change']['status'], 'review_needed')
            self.assertEqual(stage['sampling'][0]['latent_source'], 'TextEncodeQwenImage21')
            self.assertEqual(stage['sampling'][0]['steps'], 40)
            self.assertEqual(stage['cache']['device'], 'off')
            self.assertNotIn('test-owner-token', json.dumps(details))
            self.assertNotIn(str(self.root), json.dumps(details))
        before = len(self.backend.session.graphs)
        Pipeline(project, self.backend).prepare_options()
        self.assertEqual(len(self.backend.session.graphs), before)
        self.assertEqual(self.manager.snapshot(identity)['material_warnings'], status['material_warnings'])

    def test_commercial_without_name_does_not_inject_branding(self):
        data = self.payload()
        data['preferences'].pop('business_name')
        response = self.post('api/projects', data)
        self.assertEqual(response.status_code, 201, response.text)
        self.manager.worker.join(10)
        cfg = json.loads((self.manager.project(response.json()['id'])/'project.json').read_text())
        self.assertEqual(cfg['business_name'], '')
        self.assertNotIn('ALEX', cfg['design_prompt'])
        self.assertIn(prompts.NO_LOGOS, cfg['design_prompt'])
        self.assertEqual(cfg['cleanup_prompt'], prompts.CLEANUP)

    def test_direct_edition_upload_video_refresh_and_download_over_http(self):
        from studio.settings import DIRECT_PIPELINE
        with patch('studio.pipeline.DEFAULT_PIPELINE', DIRECT_PIPELINE):
            identity = self.create()
            project = self.manager.project(identity)
            snapshot = requests.get(self.url + f'api/projects/{identity}').json()
            self.assertEqual(snapshot['status'], 'complete')
            self.assertFalse(snapshot['has_base_design_stage'])
            self.assertEqual(len(self.backend.session.graphs), 3)
            self.assertEqual(self.backend.session.graphs[1]['9']['inputs']['steps'], 60)
            for option in (1, 2):
                response = requests.get(self.url + f'files/{identity}/option_{option}.png')
                self.assertEqual(response.status_code, 200)
            response = self.post(f'api/projects/{identity}/video', {'option': 1, 'seconds': 12, 'movement': 'curve'})
            self.assertEqual(response.status_code, 202)
            self.manager.worker.join(10)
            self.assertEqual(self.manager.snapshot(identity)['status'], 'complete')
            with zipfile.ZipFile(project / 'deliverables.zip') as archive:
                self.assertIn(identity + '/option_1.png', archive.namelist())
                self.assertNotIn(identity + '/design_1.png', archive.namelist())
                self.assertIn('60 steps each', archive.read(identity + '/project_summary.txt').decode())
            response = self.post(f'api/projects/{identity}/redesign', {})
            self.assertEqual(response.status_code, 202)
            self.manager.worker.join(10)
            fresh = self.manager.snapshot(response.json()['id'])
            self.assertEqual(fresh['status'], 'complete')
            self.assertFalse(fresh['has_base_design_stage'])
            self.assertEqual(len(self.backend.session.graphs), 6)  # cleanup + 2 designs + video + 2 refreshed designs

    def test_upload_generate_select_video_and_download_over_http(self):
        identity = self.create()
        project = self.manager.project(identity)
        status = requests.get(self.url+f'api/projects/{identity}').json()
        self.assertEqual(status['status'], 'complete')
        self.assertTrue(status['images_ready'])
        self.assertIn('images.zip', status['files'])
        self.assertEqual(len(self.backend.session.graphs), 5)
        for graph in self.backend.session.graphs[1:3]:
            self.assertIn('commercial bakery in a minimal theme', graph['6']['inputs']['prompt'])
            self.assertNotIn('%', graph['6']['inputs']['prompt'])
        for graph in self.backend.session.graphs[3:5]:
            self.assertIn('Show both wood and marble', graph['7']['inputs']['prompt'])
            self.assertNotIn('%', graph['7']['inputs']['prompt'])
        with zipfile.ZipFile(io.BytesIO(requests.get(self.url+f'files/{identity}/images.zip').content)) as archive:
            names=archive.namelist()
            for option in (1, 2):
                name=f'design_{option}.png'
                self.assertIn(name,status['files'])
                response=requests.get(self.url+f'files/{identity}/'+name)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.content,(project/name).read_bytes())
                self.assertEqual(archive.read(f'{identity}/{name}'),response.content)
            self.assertTrue(any(n.endswith('design_summary.txt') for n in names))
            self.assertFalse(any('/state/' in n or '/model/' in n or 'project.json' in n for n in names))
        response = self.post(f'api/projects/{identity}/video', {'option':2, 'seconds':9, 'movement':'up-down'})
        self.assertEqual(response.status_code, 202, response.text)
        self.manager.worker.join(10)
        status = self.manager.snapshot(identity)
        self.assertEqual(status['selected'], 2)
        self.assertEqual(status['video'], {'seconds':9, 'movement':'up-down'})
        self.assertIn('deliverables.zip', status['files'])
        self.assertTrue((project/'cleaned.png').is_file())
        self.assertTrue((project/'design_1.png').exists())
        with zipfile.ZipFile(project/'deliverables.zip') as archive:
            for option in (1, 2):
                self.assertEqual(archive.read(f'{identity}/design_{option}.png'),(project/f'design_{option}.png').read_bytes())
        response = requests.get(self.url+f'files/{identity}/showcase.mp4', headers={'Range':'bytes=0-3'})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, b'fake')
        self.assertTrue(response.headers['Content-Range'].startswith('bytes 0-3/'))
        self.assertEqual(requests.get(self.url+f'files/{identity}/showcase.mp4', headers={'Range':'bytes=999-'}).status_code, 416)

    def test_private_routes_block_cross_origin_posts_and_internal_files(self):
        self.assertEqual(requests.get(self.url.replace('test-owner-token/', '')+'api/projects').status_code, 404)
        self.assertEqual(requests.post(self.url+'api/projects',json=self.payload()).status_code, 403)
        self.assertEqual(self.post('api/projects',self.payload(),headers={'Origin':'https://foreign.example'}).status_code,403)
        identity = self.create()
        for name in ('project.json', 'web_job.json', '.env', 'state/option_1.json', '../project.json', 'model/design_1.png'):
            self.assertEqual(requests.get(self.url+f'files/{identity}/'+name).status_code,404,name)
        (self.manager.project(identity)/'selected.png').symlink_to(self.manager.project(identity)/'project.json')
        self.assertEqual(requests.get(self.url+f'files/{identity}/selected.png').status_code,404)
        html=requests.get(self.url)
        self.assertEqual(html.status_code,200)
        self.assertIn("frame-ancestors 'none'",html.headers['Content-Security-Policy'])
        self.assertEqual(html.headers['Referrer-Policy'],'no-referrer')

    def test_designs_remain_available_when_material_pass_fails(self):
        self.backend.session.fail_ids.add('4')
        identity=self.create()
        status=self.manager.snapshot(identity)
        self.assertFalse(status['images_ready'])
        self.assertEqual(status['status'],'failed')
        for name in ('design_1.png','design_2.png'):
            self.assertIn(name,status['files'])
            self.assertEqual(requests.get(self.url+f'files/{identity}/{name}').status_code,200)

    def test_changed_or_deleted_design_exports_are_not_shared_and_do_not_break_old_results(self):
        identity=self.create();project=self.manager.project(identity)
        (project/'design_1.png').write_bytes(b'not the checkpointed design')
        (project/'design_2.png').unlink()
        status=self.manager.snapshot(identity)
        self.assertTrue(status['images_ready'])
        for name in ('design_1.png','design_2.png'):
            self.assertNotIn(name,status['files'])
            self.assertEqual(requests.get(self.url+f'files/{identity}/{name}').status_code,404)
        self.assertEqual(requests.get(self.url+f'files/{identity}/option_1.png').status_code,200)

    def test_cloudflare_origin_works_when_proxy_rewrites_host(self):
        self.manager.public_host = 'example-studio.trycloudflare.com'
        response = self.post('api/projects', self.payload(), headers={
            'Origin': 'https://example-studio.trycloudflare.com'})
        self.assertEqual(response.status_code, 201, response.text)
        self.manager.worker.join(10)
        self.assertEqual(self.post('api/projects', self.payload(), headers={
            'Origin': 'https://foreign.example'}).status_code, 403)

    def test_partial_image_export_is_not_shown_or_served(self):
        identity = self.create()
        path = self.manager.project(identity) / 'state/option_1.json'
        checkpoint = json.loads(path.read_text())
        checkpoint.pop('export_sha256')
        atomic_json(path, checkpoint)
        status = self.manager.snapshot(identity)
        self.assertFalse(status['images_ready'])
        self.assertNotIn('option_1.png', status['files'])
        self.assertEqual(requests.get(self.url+f'files/{identity}/option_1.png').status_code, 404)

    def test_invalid_upload_and_questionnaire_fail_before_creating_a_project(self):
        for mutate in (lambda p:p.update(image='invalid'),
                       lambda p:p['preferences'].update(subtype='house'),
                       lambda p:p['preferences'].update(seed=True),
                       lambda p:p['preferences'].update(business_name='a '*41),
                       lambda p:p['preferences'].update(path='/tmp/attack')):
            data=self.payload();mutate(data)
            response=self.post('api/projects',data)
            self.assertEqual(response.status_code,400,response.text)
        data=self.payload();data['measurements']={'width':40}
        self.assertEqual(self.post('api/projects',data).status_code,400)
        self.assertEqual(list(self.manager.projects.iterdir()),[])
        with self.assertRaises(ValueError):
            decode_upload(base64.b64encode(b'<svg/>').decode())
        with self.assertRaises(ValueError):
            decode_upload('A'*(MAX_IMAGE*4//3+8))

    def test_busy_requests_do_not_create_extra_projects(self):
        entered, release = threading.Event(), threading.Event()
        def wait(classes):
            entered.set(); release.wait(10)
        self.backend.preflight=wait
        response=self.post('api/projects',self.payload())
        self.assertEqual(response.status_code,201)
        self.assertTrue(entered.wait(2))
        try:
            self.assertEqual(self.post('api/projects',self.payload()).status_code,409)
            self.assertEqual(len(list(self.manager.projects.iterdir())),1)
        finally:
            release.set();self.manager.worker.join(10)

    def test_failed_material_job_retries_without_rerolling_or_regenerating_designs(self):
        self.backend.session.fail_ids.add('5')
        identity=self.create()
        first=self.manager.snapshot(identity)
        self.assertEqual(first['status'],'failed')
        cfg=json.loads((self.manager.project(identity)/'project.json').read_text())
        self.backend.session.fail_ids.clear()
        response=self.post(f'api/projects/{identity}/resume',{})
        self.assertEqual(response.status_code,202,response.text)
        self.manager.worker.join(10)
        self.assertTrue(self.manager.snapshot(identity)['images_ready'])
        self.assertEqual(len(self.backend.session.graphs),6)
        current=json.loads((self.manager.project(identity)/'project.json').read_text())
        self.assertEqual(cfg['material_options'],current['material_options'])

    def test_video_retry_preserves_requested_settings_when_engine_is_offline(self):
        identity=self.create()
        def unavailable(classes):
            raise RuntimeError('Connection refused')
        self.backend.preflight=unavailable
        self.post(f'api/projects/{identity}/video',{'option':1,'seconds':15,'movement':'curve-rise'})
        self.manager.worker.join(10)
        self.assertEqual(self.manager.snapshot(identity)['status'],'failed')
        self.backend.preflight=lambda classes:None
        self.post(f'api/projects/{identity}/resume',{})
        self.manager.worker.join(10)
        self.assertEqual(self.manager.snapshot(identity)['video'],{'seconds':15,'movement':'curve-rise'})

    def test_restart_marks_inflight_web_job_interrupted_and_reuses_saved_gpu_jobs(self):
        identity=self.create()
        root=self.manager.project(identity)
        atomic_json(root/'web_job.json',{'status':'running','operation':'images','stage':'Finishing'})
        restarted=StudioManager(self.root,backend_factory=lambda:self.backend)
        self.assertEqual(restarted.snapshot(identity)['status'],'interrupted')
        restarted.resume(identity);restarted.worker.join(10)
        self.assertEqual(restarted.snapshot(identity)['status'],'complete')
        self.assertEqual(len(self.backend.session.graphs),5)

    def test_model_prompts_saved_once_and_preview_exposes_no_credentials(self):
        identity=self.create();project=self.manager.project(identity)
        original=json.loads((project/'project.json').read_text())
        self.assertIn('Create a front elevation design',original['design_prompt'])
        self.assertNotIn('%',original['material_prompts']['1'])
        with patch('studio.prompts.balanced_elevation_prompt',side_effect=AssertionError('saved prompts only')):
            Pipeline(project,self.backend).prepare_options()
        status=requests.get(self.url+f'api/projects/{identity}').text
        self.assertNotIn(str(self.root),status)
        self.assertNotIn('design_prompt',status)
        self.assertEqual(len(self.backend.session.graphs),5)

    def test_new_video_backs_up_old_video_and_reuses_images(self):
        identity=self.create()
        self.post(f'api/projects/{identity}/video',{'option':1,'seconds':9,'movement':'curve'})
        self.manager.worker.join(10)
        previous_revision = self.manager.snapshot(identity)['revision']
        response=self.post(f'api/projects/{identity}/video',{'option':1,'seconds':12,'movement':'curve-rise','new_video':True})
        self.assertEqual(response.status_code,202,response.text)
        self.manager.worker.join(10)
        self.assertEqual(len(self.backend.session.graphs),7)
        self.assertEqual(self.manager.snapshot(identity)['video'],{'seconds':12,'movement':'curve-rise'})
        self.assertGreater(self.manager.snapshot(identity)['revision'], previous_revision)
        self.assertTrue(list((self.manager.project(identity)/'previous_videos').glob('*/showcase.mp4')))
        self.assertEqual(self.post(f'api/projects/{identity}/video',{'option':2,'seconds':12,'movement':'curve','new_video':True}).status_code,400)

    def test_refresh_creates_two_new_designs_reuses_cleanup_and_preserves_completed_parent(self):
        identity=self.create();parent=self.manager.project(identity)
        self.post(f'api/projects/{identity}/video',{'option':1,'seconds':9,'movement':'curve'})
        self.manager.worker.join(10)
        old=json.loads((parent/'project.json').read_text())
        # Explicit refresh upgrades prompts, even from a saved older design policy.
        old.update(version=10,design_prompt='Use 30% wood',material_prompts={'1':'Use 30% wood','2':'Use all marble'})
        atomic_json(parent/'project.json',old)
        before={p.relative_to(parent).as_posix():digest(p) for p in parent.rglob('*') if p.is_file()}
        response=self.post(f'api/projects/{identity}/redesign',{})
        self.assertEqual(response.status_code,202,response.text)
        child_id=response.json()['id'];self.assertNotEqual(identity,child_id)
        self.manager.worker.join(10)
        child=self.manager.project(child_id);cfg=json.loads((child/'project.json').read_text())
        status=self.manager.snapshot(child_id)
        self.assertEqual(status['status'],'complete')
        self.assertEqual(status['design_round'],2)
        self.assertEqual(status['parent_project'],identity)
        self.assertIsNone(status['selected'])
        self.assertIsNone(status['video'])
        self.assertTrue(status['can_redesign'])
        self.assertEqual(cfg['version'],16)
        self.assertEqual(cfg['requested_seed'],-1)
        self.assertNotEqual(cfg['seed'],old['seed'])
        self.assertEqual(cfg['business_name'],old['business_name'])
        self.assertNotIn('%',cfg['design_prompt'])
        self.assertNotIn('%',cfg['material_prompts']['1'])
        self.assertEqual(digest(child/'cleaned.png'),digest(parent/'cleaned.png'))
        self.assertEqual(digest(child/'original.png'),digest(parent/'original.png'))
        self.assertEqual(digest(child/'model/cleaned.png'),digest(parent/'model/cleaned.png'))
        self.assertFalse((child/'state/cleaned_workflow.json').exists())
        self.assertFalse((child/'model/cleaned.png').is_symlink())
        self.assertEqual(len(self.backend.session.graphs),10)  # Parent 5 + video + four fresh passes.
        self.assertEqual(before,{p.relative_to(parent).as_posix():digest(p) for p in parent.rglob('*') if p.is_file()})
        for graph in self.backend.session.graphs[6:]:
            saves=[n for n in graph.values() if n['class_type']=='SaveImage']
            self.assertTrue(all(child_id in n['inputs']['filename_prefix'] for n in saves))
        with zipfile.ZipFile(child/'images.zip') as bundle:
            self.assertFalse(any('showcase' in name for name in bundle.namelist()))

    def test_repeated_refresh_has_new_rounds_and_reuses_copied_cleanup_on_resume(self):
        original=self.create()
        first=self.post(f'api/projects/{original}/redesign',{}).json()['id']
        self.manager.worker.join(10)
        self.backend.session.fail_ids.add('10')
        second=self.post(f'api/projects/{original}/redesign',{}).json()['id']
        self.manager.worker.join(10)
        self.assertEqual(self.manager.snapshot(second)['design_round'],3)
        self.assertEqual(self.manager.snapshot(second)['status'],'failed')
        cfg=json.loads((self.manager.project(second)/'project.json').read_text())
        self.backend.session.fail_ids.clear()
        self.post(f'api/projects/{second}/resume',{})
        self.manager.worker.join(10)
        self.assertTrue(self.manager.snapshot(second)['images_ready'])
        self.assertEqual(json.loads((self.manager.project(second)/'project.json').read_text())['seed'],cfg['seed'])
        self.assertEqual(len(self.backend.session.graphs),14)
        self.assertEqual(len(self.manager.list_projects()['projects']),3)
        # Refreshing a refreshed round follows the same cleanup path, without a cleanup workflow.
        third=self.post(f'api/projects/{first}/redesign',{}).json()['id'];self.manager.worker.join(10)
        self.assertEqual(self.manager.snapshot(third)['design_round'],4)
        self.assertEqual(len(self.backend.session.graphs),18)

    def test_refresh_rejects_busy_invalid_and_changed_cleanup_without_touching_parent(self):
        identity=self.create();parent=self.manager.project(identity)
        self.assertEqual(self.post(f'api/projects/{identity}/redesign',{'seed':3}).status_code,400)
        self.manager.active=identity
        try:self.assertEqual(self.post(f'api/projects/{identity}/redesign',{}).status_code,409)
        finally:self.manager.active=None
        (parent/'model/cleaned.png').write_bytes(png('red',(200,180)))
        self.assertEqual(self.post(f'api/projects/{identity}/redesign',{}).status_code,400)
        self.assertEqual(len(self.manager.list_projects()['projects']),1)
        self.assertTrue(self.manager.snapshot(identity)['images_ready'])

    def test_project_history_does_not_hide_results_after_100_rounds(self):
        cfg={'building_type':'residential','subtype':'house','theme':'modern'}
        for i in range(105):atomic_json(self.manager.projects/f'round-{i:03}'/'project.json',cfg)
        self.assertEqual(len(self.manager.list_projects()['projects']),105)

    def test_report_endpoint_reuses_designs_and_bundles_client_files(self):
        from test_estimates import cache_observations, geometry_observation
        from studio.estimates import geometry_fingerprint
        identity=self.create();project=self.manager.project(identity)
        cache_observations(project)
        geometry=geometry_observation()
        geometry['checks']['camera_view']='changed'
        geometry['notes']=['Final image is zoomed in.']
        atomic_json(project/'state/geometry_2_analysis.json',
                    {'fingerprint':geometry_fingerprint(project,2),'analysis':geometry})
        response=self.post(f'api/projects/{identity}/report',{'mode':'auto','waste_percent':10})
        self.assertEqual(response.status_code,202,response.text)
        self.manager.worker.join(10)
        status=self.manager.snapshot(identity)
        self.assertEqual(status['material_report']['status'],'complete')
        self.assertEqual(status['reports'][0]['rows'][0]['area_m2_range'],[4.42,14.6])
        self.assertFalse(status['reports'][1]['area_available'])
        self.assertIn('camera angle or framing',status['reports'][1]['area_unavailable_reasons'][0])
        self.assertEqual(status['measurements'],{'mode':'auto','waste_percent':10})
        self.assertEqual(self.post(f'api/projects/{identity}/report',{'width':40,'height':30}).status_code,400)
        self.assertEqual(len(self.backend.session.graphs),5)
        self.assertEqual(requests.get(self.url+f'files/{identity}/materials_1.html').status_code,200)
        self.assertEqual(requests.get(self.url+f'files/{identity}/material-report.css').status_code,200)
        for name in ('material_report.log','estimate_settings.json','material_report_state.json'):
            self.assertEqual(requests.get(self.url+f'files/{identity}/'+name).status_code,404)
        self.assertEqual(requests.get(self.url+f'files/{identity}/state/geometry_1_analysis.json').status_code,404)
        with zipfile.ZipFile(project/'images.zip') as archive:
            self.assertIn(project.name+'/materials_1.html',archive.namelist())
            self.assertFalse(any('/state/' in name for name in archive.namelist()))
        self.post(f'api/projects/{identity}/video',{'option':1,'seconds':9,'movement':'curve'})
        self.manager.worker.join(10)
        with zipfile.ZipFile(project/'deliverables.zip') as archive:
            self.assertIn(project.name+'/materials_2.csv',archive.namelist())
            self.assertNotIn(project.name+'/material_report.log',archive.namelist())

    def test_automatic_report_failure_does_not_lose_ready_designs_or_zip(self):
        with patch.dict('os.environ',{'MATERIAL_REPORTS':'1','QWEN_VL_PYTHON':'/missing/report/python'}):
            identity=self.create()
        status=self.manager.snapshot(identity)
        self.assertEqual(status['status'],'complete')
        self.assertEqual(status['material_report']['status'],'failed')
        self.assertTrue(status['images_ready'])
        self.assertIn('images.zip',status['files'])
        self.assertEqual(status['reports'],[])


if __name__=='__main__':
    unittest.main()
