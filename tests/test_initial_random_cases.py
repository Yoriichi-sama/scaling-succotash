import base64
from pathlib import Path
from html.parser import HTMLParser

import pytest
from PIL import Image

from studio import material_batch as mb, pipeline
from studio.settings import V18_PIPELINE
from studio.storage import atomic_json, digest
from studio.webapp import StudioManager
from studio.comfy import ComfyClient
from test_pipeline import FakeComfySession


class InitialForm(HTMLParser):
    def __init__(self):
        super().__init__(); self.in_form=False; self.cases=[]; self.selects=[]
    def handle_starttag(self, tag, attrs):
        a=dict(attrs)
        if tag=='form' and a.get('id')=='design-form': self.in_form=True
        if self.in_form and tag=='button' and 'data-create-case' in a:
            self.cases.append(a['data-create-case']); assert a['type']=='button'
        if self.in_form and tag=='select': self.selects.append(a.get('id'))
    def handle_endtag(self,tag):
        if tag=='form': self.in_form=False


def test_initial_form_buttons():
    page=InitialForm(); page.feed((Path(__file__).resolve().parents[1]/'web/index.html').read_text())
    assert set(page.cases)==set(mb.RANDOM_CASE_MAP)
    assert len(page.cases)==7
    assert not any((s or '').startswith('sku-') for s in page.selects)


@pytest.fixture
def setup(tmp_path,monkeypatch):
    cat=tmp_path/'catalog';cat.mkdir();rows={}
    for fam,color in [('wood','brown'),('acp','gray'),('marble','white')]:
        Image.new('RGB',(96,64),color).save(cat/f'{fam}.png')
        rows[fam]=[{'id':fam+'1','name':fam,'path':f'{fam}.png'}]
    atomic_json(cat/'products/catalog.json',rows)
    monkeypatch.setattr(pipeline,'ROOT',cat)
    monkeypatch.setattr(pipeline,'DEFAULT_PIPELINE',V18_PIPELINE)
    monkeypatch.setenv('STUDIO_GENERATION_MODE','v22')
    monkeypatch.setenv('STUDIO_V22_VISION_GROUNDING','0')
    monkeypatch.setenv('MATERIAL_REPORTS','0')
    monkeypatch.setenv('STUDIO_V22_ENFORCE_PROTECTED','0')
    backend=ComfyClient(data_dir=tmp_path); backend.session=FakeComfySession(); backend.preflight=lambda classes:None
    manager=StudioManager(tmp_path,backend_factory=lambda:backend)
    monkeypatch.setattr(manager,'_start',lambda root,operation:None)
    monkeypatch.setattr(manager,'snapshot',lambda identity:{'id':identity})
    photo=tmp_path/'building.png'; Image.new('RGB',(192,160),'beige').save(photo)
    body={'image':base64.b64encode(photo.read_bytes()).decode(),'preferences':{'seed':777}}
    return cat,backend,manager,body


@pytest.mark.parametrize('key,fams',[(k,f) for k,_,f in mb.RANDOM_CASES])
def test_create_combination_reaches_qwen_graph(setup,key,fams):
    cat,backend,manager,body=setup
    result=manager.create({**body,'random_case':key})
    root=manager.projects/result['id']; p=pipeline.Pipeline(root,backend)
    for i in ('1','2'):
        assert {r['family'] for r in p.config['direct_material_options'][i]}==set(fams)
    assert [r['id'] for r in p.config['direct_material_options']['1']]==[r['id'] for r in p.config['direct_material_options']['2']]
    p.prepare_options()
    assert len(backend.session.graphs)==5
    for graph,option in zip(backend.session.graphs[3:],('1','2')):
        assert len([k for k in graph['7']['inputs'] if k.startswith('images.image_')])==1+len(fams)
        for index,row in enumerate(p.config['direct_material_options'][option],2):
            node=graph['7']['inputs'][f'images.image_{index}'][0]
            assert graph[node]['inputs']['image']=='studio_'+digest(root/row['reference'])+'.png'


def test_missing_and_invalid_fail_before_generation(setup):
    cat,backend,manager,body=setup
    (cat/'marble.png').unlink()
    for key,message in [('marble','No valid marble'),('all-tests','Choose one material combination')]:
        with pytest.raises(ValueError,match=message):manager.create({**body,'random_case':key})
    with pytest.raises(ValueError,match='not both'):
        manager.create({**body,'random_case':'wood','selected_skus':{}})
    assert not list(manager.projects.iterdir())
    assert not backend.session.graphs
