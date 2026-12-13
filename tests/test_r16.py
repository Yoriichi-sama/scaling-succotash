"""R16 — automatic delivery and product-independent 2511 regression tests."""
import json
from pathlib import Path
from zipfile import ZipFile

from studio import pipeline, webapp, prompts_v18
from studio.storage import atomic_json, digest
from test_initial_random_cases import setup


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def test_same_2511_jobs_for_different_sheets(setup):
    _, backend, m, body = setup
    def run(case):
        root = m.projects / m.create({**body, 'random_case':case})['id']
        pos = len(backend.session.graphs)
        m._run(root, dict(operation="images"))
        snap = webapp.StudioManager.snapshot(m, root.name)
        assert snap['images_ready'] and 'images.zip' in snap['files'], snap['error']
        graphs = backend.session.graphs[pos:]
        assert len(graphs) == 5
        for graph in graphs[:3]:
            assert sum(n['class_type']=='LoadImage' for n in graph.values()) == 1
        for i in (1,2):
            meta = read(root / f'material_inputs_{i}.json')
            assert [r['family'] for r in meta['uploaded_references'][1:]] == (
                ['wood'] if case=='wood' else ['wood','acp','marble'])
        # Fake session emits distinct outputs for distinct job IDs. Compare conditioning,
        # normalizing only the job's path and the fake cleaned file name.
        encoded = json.dumps(graphs[:3],sort_keys=True).replace(root.name,'PROJECT')
        return encoded.replace(digest(root/'model/cleaned.png'),'CLEANED')
    assert run('wood') == run('all')


def test_no_drawing_ui_and_no_manual_submission():
    web = Path(__file__).resolve().parents[1]/'web'
    ui = (web/'index.html').read_text(encoding='utf8') + (web/'app.js').read_text(encoding='utf8')
    for forbidden in ('Place the sheets myself', 'map-board', 'Mark panels', 'Waiting for panel selection',
                      'Apply marked sheets','guided:', 'payload.surface_map','Fix missed panels'):
        assert forbidden not in ui
    assert 'finish-dialog' in ui and 'Generate 2 new designs' in ui


def test_discard_old_guided_flag_and_resume_saved_bases(setup,monkeypatch):
    _, backend, m, body = setup
    root = m.projects / m.create({**body,'random_case':'all'})['id']
    orig = pipeline.Pipeline(root,backend)
    class Pause(Exception):
        pass
    def pause():
        raise Pause
    with monkeypatch.context() as patch:
        patch.setattr(backend,'release',pause)
        try:
            orig.prepare_options()
        except Pause:
            pass
    assert len(backend.session.graphs)==3
    old = read(root/'project.json')
    old.update(guided=True,status='AWAITING_PANELS',material_status='awaiting_panels',
               design_prompt_revision='r15-adaptive')
    atomic_json(root/'project.json',old)
    atomic_json(root/'web_job.json',dict(operation='images',status='complete',stage='Mark the remaining panels'))
    before={s:digest(root/s) for s in ('cleaned.png','design_1.png','design_2.png')}
    snap=webapp.StudioManager.snapshot(m,root.name)
    assert not snap.get('guided') and snap['status']!='complete'
    assert len(backend.session.graphs)==3
    monkeypatch.setattr(m,'_start',webapp.StudioManager._start.__get__(m))
    m.resume(root.name)
    m.worker.join(timeout=20)
    assert not m.worker.is_alive()
    snap=webapp.StudioManager.snapshot(m,root.name)
    assert snap['images_ready'] and 'images.zip' in snap['files'],snap['error']
    assert len(backend.session.graphs)==5
    assert all(digest(root/s)==sha for s,sha in before.items())
    assert all(len(read(root/f'material_inputs_{i}.json')['uploaded_references'])==4 for i in (1,2))
    # A fresh pair requested from a saved R15 project must also run automatically.
    old.update(guided=True)
    atomic_json(root/'project.json',old)
    fresh=m.projects/m.redesign(root.name,{})['id']
    m.worker.join(timeout=20)
    assert not m.worker.is_alive()
    snap=webapp.StudioManager.snapshot(m,fresh.name)
    assert snap['images_ready'] and not snap.get('guided') and 'images.zip' in snap['files'],snap['error']
    assert len(backend.session.graphs)==9
    assert snap['selected_skus']==webapp.StudioManager.snapshot(m,root.name)['selected_skus']
    with ZipFile(fresh/'images.zip') as z:
        assert z.testzip() is None


def test_design_brief_cannot_read_products():
    class Architecture(dict):
        permitted={'building_type','theme','subtype','palette','finish','lighting_mode'}
        def get(self,k,default=None):
            assert k in self.permitted
            return super().get(k,default)
        def __getitem__(self,k):
            assert k in self.permitted
            return super().__getitem__(k)
    cfg=Architecture(building_type='residential',subtype='house',theme='modern',
                     palette='sage',finish='satin',lighting_mode='soft-dusk')
    for i in (1,2):
        p=prompts_v18.v22_design_prompt(cfg,i)
        for marker in ('completely finished','recognizable main entrance','finished doors','frames, glazing',
                       'clean paving','restrained landscaping','Do not cover every wall','early dusk',
                       'cream and muted sage green','satin walls'):
            assert marker in p
        assert 'open bays, steps' not in p




def test_launcher_worker_round_trip(setup):
    """Exercise actual loopback HTTP, launcher, worker, fake Comfy jobs and ZIP delivery."""
    import http.client
    import threading
    from http.server import ThreadingHTTPServer
    from io import BytesIO
    import requests
    from studio_local import LocalStudio

    cat, backend, _, body = setup
    m = webapp.StudioManager(cat.parent,backend_factory=lambda:backend)
    with ThreadingHTTPServer(('127.0.0.1',0),webapp.make_handler(m,'fixture')) as worker, LocalStudio(
            "fixture123","local-only-test","fixture") as launcher:
        launcher.connect=lambda:http.client.HTTPConnection('127.0.0.1',worker.server_port,timeout=8)
        pool=[threading.Thread(target=server.serve_forever,daemon=True) for server in (worker,launcher)]
        for t in pool:
            t.start()
        try:
            base = launcher.origin + launcher.prefix
            client=requests.Session()
            client.trust_env=False
            def submit(route,payload):
                resp=client.post(base+'api/projects'+route,json=payload,
                    headers={'X-Studio-Request':'1','Origin':launcher.origin},timeout=10)
                assert resp.status_code in (201,202),resp.text
                identity=resp.json()['id']
                m.worker.join(timeout=20)
                assert not m.worker.is_alive()
                snap=client.get(base+'api/projects/'+identity,timeout=10).json()
                assert snap['images_ready'] and 'images.zip' in snap['files'],snap.get('error')
                result=client.get(base+'files/'+identity+'/images.zip',timeout=10)
                with ZipFile(BytesIO(result.content)) as archive:
                    assert archive.testzip() is None
                    for i in (1,2):
                        for name,export in ((f'option_{i}.png',f'final_option_{i}.png'), (f'design_{i}.png',f'design_option_{i}.png')):
                            assert archive.read(identity+'/'+export)==(m.projects/identity/name).read_bytes()
                return snap
            assert 'V22 R17' in client.get(base,timeout=4).text
            assert 'guided' not in client.get(base+'app.js?v=r17',timeout=4).text
            assert not backend.session.graphs
            first=submit('',{**body,'selected_skus':{'primary_wood':'wood1','primary_acp':'acp1','marble':'marble1'}})
            assert len(backend.session.graphs)==5 and not first['mapped_options']
            second=submit('/'+first['id']+'/redesign',{})
            assert second['selected_skus']==first['selected_skus'] and len(backend.session.graphs)==9
            third=submit('/'+second['id']+'/regenerate-materials',{'selected_skus':{'primary_wood':None}})
            assert third['design_hashes']==second['design_hashes'] and len(backend.session.graphs)==11
            for i in ('1','2'):
                assert {s['id'] for s in third['selected_skus'][i]}=={'acp1','marble1'}
            assert webapp.StudioManager.snapshot(m,first['id'])['option_hashes']==first['option_hashes']
        finally:
            launcher.shutdown()
            worker.shutdown()
            for t in pool:
                t.join(timeout=3)


def test_legacy_partial_completion_preserves_valid_sibling(setup):
    _,backend,m,body=setup
    root=m.projects/m.create({**body,'random_case':'all'})['id']
    p=pipeline.Pipeline(root,backend)
    p.prepare_options()
    cfg=p.config
    cfg['guided']=True
    cfg['material_status']='awaiting_panels'
    atomic_json(root/'project.json',cfg)
    keep=digest(root/'option_1.png')
    (root/'option_2.png').unlink()
    m._run(root,dict(operation='images'))
    snap=webapp.StudioManager.snapshot(m,root.name)
    assert snap['images_ready'] and 'images.zip' in snap['files'],snap['error']
    assert len(backend.session.graphs)==6 and keep==digest(root/'option_1.png')
    assert not read(root/'project.json').get('guided')


