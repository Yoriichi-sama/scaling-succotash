import json
import threading
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
import requests
from PIL import Image

from studio import material_batch as mb
from studio.comfy import ComfyClient
from studio.storage import atomic_json, digest
from studio.webapp import StudioManager, make_handler
from test_pipeline import FakeComfySession


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    root = tmp_path / 'projects' / 'test-project'
    root.mkdir(parents=True)
    cat = tmp_path / 'catalog'
    cat.mkdir()
    rows = []
    for family, color in [('wood', 'brown'), ('acp', 'gray'), ('marble', 'white')]:
        Image.new('RGB', (96, 64), color).save(cat / f'{family}.png')
        Image.new('RGB', (96, 64), color).save(root / f'{family}.png')
        rows.append({'id': family+'01', 'name': family, 'family': family, 'role': 'marble accent' if family=='marble' else f'primary {family}', 'path': f'{family}.png', 'reference': f'{family}.png'})
    cfg = {'version': 22, 'generation_mode': 'v22-complete-elevation', 'building_type': 'residential', 'subtype': 'villa', 'theme': 'modern', 'direct_material_options': {'1': rows}, 'seed': 777, 'automatic_material_reports': False}
    atomic_json(root / 'project.json', cfg)
    Image.new('RGB', (96, 64), 'beige').save(root / 'design_1.png')
    atomic_json(root / 'state/design_1.json', {'status': 'COMPLETED', 'sha256': digest(root/'design_1.png')})
    Image.new('RGB', (96, 64), 'green').save(root / 'option_1.png')
    monkeypatch.setattr(mb, 'ROOT', cat)
    monkeypatch.setenv('STUDIO_V22_VISION_GROUNDING','0')
    monkeypatch.setenv('STUDIO_V22_MATERIAL_CFG','3.0')
    monkeypatch.setenv('STUDIO_MATERIAL_REF_MAX_DIM','768')
    monkeypatch.setenv('QWEN21_MATERIAL_STEPS','50')
    backend = ComfyClient(data_dir=tmp_path)
    backend.session = FakeComfySession()
    backend.preflight = lambda classes: None
    return root, backend


def test_six_graphs_one_base_one_seed(fixture):
    root, backend = fixture
    before = {p.name: digest(p) for p in (root/'project.json', root/'design_1.png', root/'option_1.png')}
    calls = []
    def vision_factory(project):
        def analyze(*args):
            calls.append(args)
            return {f: {'present': False, 'confidence': .99, 'surfaces': []} for f in mb.FAMILIES}
        return analyze
    summary = mb.run(root, 1, backend, seed=777, vision_factory=vision_factory)
    assert len(calls) == 1
    assert summary['status'] == 'complete'
    assert len(backend.session.graphs) == 6
    assert len(backend.session.uploads) == 4
    assert [c['status'] for c in summary['cases']] == ['complete']*6
    assert [c['families'] for c in summary['cases']] == [list(x[2]) for x in mb.CASES]
    folder = mb.run_path(root, summary['run_id'])
    for graph, (key, _, fams) in zip(backend.session.graphs, mb.CASES):
        assert graph['9']['inputs']['seed'] == 777
        assert graph['9']['inputs']['steps'] == 50
        assert graph['9']['inputs']['cfg'] == 1.0
        assert graph['4']['inputs']['image'] == backend.session.uploads[0]
        assert [graph[f'product_ref_{i}']['inputs']['image'] for i in range(2,2+len(fams))] == [backend.session.uploads[1+mb.FAMILIES.index(f)] for f in fams]
        assert len([k for k in graph['7']['inputs'] if k.startswith('images.image_')]) == 1+len(fams)
        assert (folder / f'{key}.png').is_file()
    assert before == {p.name: digest(p) for p in (root/'project.json', root/'design_1.png', root/'option_1.png')}
    assert mb.latest(root) == summary
    with zipfile.ZipFile(folder/'comparison.zip') as z:
        assert z.testzip() is None
        assert json.loads(z.read('summary.json'))['status'] == 'complete'
        assert len([n for n in z.namelist() if n.endswith('/inputs.json')]) == 6
    with pytest.raises((ValueError, FileNotFoundError)):
        mb.public_file(root,'../bad','baseline.png')
    with pytest.raises(FileNotFoundError):
        mb.public_file(root,summary['run_id'],'../project.json')


def test_missing_family_no_gpu(fixture):
    root, backend = fixture
    cfg = mb.read_json(root/'project.json')
    cfg['direct_material_options']['1'].pop()
    atomic_json(root/'project.json', cfg)
    with pytest.raises(ValueError, match='Missing: marble'):
        mb.run(root,1,backend)
    assert backend.session.graphs == []
    assert mb.latest(root)['status'] == 'failed'


def test_failure_keeps_completed_candidates(fixture):
    root, backend = fixture
    backend.session.fail_ids.add('3')
    with pytest.raises(RuntimeError):
        mb.run(root,1,backend)
    result = mb.latest(root)
    assert result['status'] == 'failed'
    assert [x['status'] for x in result['cases']] == ['complete','complete','failed','pending','pending','pending']
    assert mb.public_file(root,result['run_id'],'wood.png').is_file()


def test_authenticated_browser_batch(fixture):
    root, backend = fixture
    manager = StudioManager(root.parent.parent, backend_factory=lambda: backend)
    server = ThreadingHTTPServer(('127.0.0.1',0), make_handler(manager,'test-token'))
    thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
    url=f'http://127.0.0.1:{server.server_port}/test-token/'
    try:
        response=requests.post(url+f'api/projects/{root.name}/compare-materials',json={'option':1,'seed':123},headers={'X-Studio-Request':'1'},timeout=10)
        assert response.status_code==202,response.text
        manager.worker.join(20)
        assert not manager.worker.is_alive()
        result=requests.get(url+f'api/projects/{root.name}',timeout=10).json()
        assert result['material_comparison']['status']=='complete'
        assert result['status']=='complete'
        run_id=result['material_comparison']['run_id']
        route=f'material-comparisons/{root.name}/{run_id}/all.png'
        assert requests.get(url+route,timeout=10).status_code==200
        assert requests.get(url.replace('/test-token/','/')+route,timeout=10).status_code==404
    finally:
        server.shutdown();server.server_close()


@pytest.mark.parametrize('families,expected',[
    (('wood',),['wood']),
    (('wood','acp'),['wood','acp','wood-acp']),
    (('wood','marble'),['wood','marble','wood-marble']),
    (('acp','marble'),['acp','marble','acp-marble']),
    (('wood','acp','marble'),[x[0] for x in mb.CASES]),
])
def test_independent_catalog_selections(fixture,families,expected):
    root,backend=fixture
    cfg=mb.read_json(root/'project.json')
    rows=cfg['direct_material_options']['1']
    atomic_json(mb.ROOT/'products/catalog.json',{r['family']:[r] for r in rows})
    cfg['direct_material_options']['1']=[]
    atomic_json(root/'project.json',cfg)
    before=digest(root/'project.json')
    summary=mb.run(root,1,backend,selected_skus={f:f+'01' for f in families})
    assert [c['key'] for c in summary['cases']]==expected
    assert len(backend.session.graphs)==len(expected)
    assert len(backend.session.uploads)==1+len(families)
    assert digest(root/'project.json')==before
    assert set(summary['products'])==set(families)
    for case,graph in zip(summary['cases'],backend.session.graphs):
        assert len([k for k in graph['7']['inputs'] if k.startswith('images.image_')])==1+len(case['families'])
        assert mb.public_file(root,summary['run_id'],case['key']+'.png').is_file()


def test_explicit_invalid_sku_rejected(fixture):
    root,backend=fixture
    with pytest.raises(ValueError,match='Unavailable'):
        mb.run(root,1,backend,selected_skus={'acp':'nonexistent'})
    assert not backend.session.graphs


def test_browser_two_products(fixture):
    root,backend=fixture
    cfg=mb.read_json(root/'project.json')
    atomic_json(mb.ROOT/'products/catalog.json',{r['family']:[r] for r in cfg['direct_material_options']['1']})
    manager=StudioManager(root.parent.parent,backend_factory=lambda:backend)
    manager.compare_materials(root.name,{'option':1,'seed':123,'selected_skus':{'wood':None,'acp':'acp01','marble':'marble01'}})
    manager.worker.join(20)
    result=mb.latest(root)
    assert result['status']=='complete'
    assert [c['key'] for c in result['cases']]==['acp','marble','acp-marble']


def install_random_catalog(root):
    cfg = mb.read_json(root/'project.json')
    rows = cfg['direct_material_options']['1']
    atomic_json(mb.ROOT/'products/catalog.json', {r['family']: [r] for r in rows})
    cfg['direct_material_options']['1'] = []
    atomic_json(root/'project.json',cfg)


@pytest.mark.parametrize('key,fams', [(key,fams) for key,_,fams in mb.RANDOM_CASES])
def test_random_button_runs_exactly_one_case(fixture,key,fams):
    root,backend=fixture
    install_random_catalog(root)
    before=digest(root/'project.json')
    summary=mb.run(root,1,backend,random_case=key)
    assert summary['random_case']==key
    assert [c['key'] for c in summary['cases']]==[key]
    assert set(summary['products'])==set(fams)
    assert len(backend.session.graphs)==1
    graph=backend.session.graphs[0]
    assert len([k for k in graph['7']['inputs'] if k.startswith('images.image_')])==1+len(fams)
    assert digest(root/'project.json')==before
    assert mb.public_file(root,summary['run_id'],key+'.png').is_file()


def test_random_all_seven_same_swatches(fixture):
    root,backend=fixture
    install_random_catalog(root)
    summary=mb.run(root,1,backend,seed=123,random_case='all-tests')
    assert len(backend.session.graphs)==7
    assert len(backend.session.uploads)==4
    assert [c['key'] for c in summary['cases']]==[c[0] for c in mb.RANDOM_CASES]
    for case,graph in zip(summary['cases'],backend.session.graphs):
        assert graph['9']['inputs']['seed']==123
        assert [graph[f'product_ref_{i}']['inputs']['image'] for i in range(2,2+len(case['families']))]==[backend.session.uploads[1+mb.FAMILIES.index(f)] for f in case['families']]


def test_random_missing_family_and_bad_case(fixture):
    root,backend=fixture
    install_random_catalog(root)
    (mb.ROOT/'marble.png').unlink()
    manager=StudioManager(root.parent.parent,backend_factory=lambda:backend)
    with pytest.raises(ValueError,match='No valid marble'):
        manager.compare_materials(root.name,{'option':1,'random_case':'acp-marble'})
    with pytest.raises(ValueError,match='Unknown material test'):
        manager.compare_materials(root.name,{'option':1,'random_case':'invalid'})
    assert not backend.session.graphs
    assert not manager.active


def test_random_browser_api(fixture):
    root,backend=fixture
    install_random_catalog(root)
    manager=StudioManager(root.parent.parent,backend_factory=lambda:backend)
    server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(manager,'test-token'))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    url=f'http://127.0.0.1:{server.server_port}/test-token/'
    try:
        page=requests.get(url,timeout=10)
        assert page.status_code==200
        for key in [c[0] for c in mb.RANDOM_CASES]+['all-tests']:
            assert f'data-material-case="{key}"' in page.text
        assert 'id="comparison-wood"' not in page.text
        assert requests.get(url+'app.js?v=r7',timeout=10).status_code==200
        response=requests.post(url+f'api/projects/{root.name}/compare-materials',json={'option':1,'seed':456,'random_case':'acp-marble'},headers={'X-Studio-Request':'1'},timeout=10)
        assert response.status_code==202,response.text
        manager.worker.join(20)
        assert not manager.worker.is_alive()
        result=mb.latest(root)
        assert result['status']=='complete'
        assert [c['key'] for c in result['cases']]==['acp-marble']
        assert len(backend.session.graphs)==1
    finally:
        server.shutdown();server.server_close()
