"""R14.3. Two independent designs and repeat runs, with no GPU."""
import json
import numpy as np
import pytest
from PIL import Image
from studio.pipeline import Pipeline
from studio.webapp import StudioManager
from studio.v22 import regenerate_materials
from studio.storage import atomic_json,digest
from test_initial_random_cases import setup


def create(setup,case='all'):
    cat,backend,m,body=setup
    root=m.projects/m.create({**body,'random_case':case})['id']
    return Pipeline(root,backend)


def test_fixed_seed_repeats_selection_and_five_stage_seeds(setup):
    cat,backend,m,body=setup
    data=json.loads((cat/'products/catalog.json').read_text())
    for fam,rows in data.items():
        for i in range(2,7):
            path=f'{fam}{i}.png'
            Image.new('RGB',(96,64),(30*i,90,126)).save(cat/path)
            rows.append(dict(id=fam+str(i),name=fam,path=path))
    atomic_json(cat/'products/catalog.json',data)
    first=create(setup).config
    assert len(set(first['stage_seeds'].values()))==5
    for _ in range(2):
        other=create(setup).config
        assert other['stage_seeds']==first['stage_seeds']
        assert other['user_selected_skus']==first['user_selected_skus']
    body['preferences']['seed']=-1
    assert create(setup).config['stage_seeds']!=first['stage_seeds']


@pytest.mark.parametrize('case',['all','acp-marble'])
def test_both_designs_keep_distinct_targets_and_references(setup,case,monkeypatch):
    monkeypatch.setenv('STUDIO_V22_MATERIAL_ORDER','marble,acp,wood')
    p=create(setup,case)
    p.prepare_options()
    assert len(p.backend.session.graphs)==5
    for n in (1,2):
        brief=p.config['design_prompts'][str(n)]
        assert 'selected finish' not in brief
        inputs=json.loads((p.project/f'material_inputs_{n}.json').read_text())
        prompt=inputs['prompt']
        from studio.quality import generation_details
        detail=generation_details(p.project)['stages'][f'option_{n}']
        assert detail['reference_order'][1:]==[row['family'] for row in inputs['uploaded_references'][1:]]
        for family,surface in (('acp','smooth opaque panels'),('marble','distinct solid wall accents')):
            assert surface not in brief and surface in prompt
            ref=next(r for r in inputs['uploaded_references'] if r.get('family')==family)
            assert prompt.count(ref['token'])==1
            assert ref['token'] in next(s for s in prompt.split('.') if surface in s)
        assert 'paint' in prompt and 'doors' in prompt
        assert ('wood cladding' in prompt)==(case=='all')
    assert 'alternative entrance-finish' in p.config['design_prompts']['2']


def test_no_silent_auto_drop_or_sibling_overwrite(setup):
    cat,backend,m,body=setup
    p=create(setup)
    p.prepare_options()
    files=[p.project/f'option_{i}.png' for i in (1,2)]
    original=list(map(digest,files))
    with pytest.raises(ValueError,match='marble'):
        (cat/'marble.png').unlink()
        regenerate_materials(p,option=2,selected_skus={'marble':'auto'})
    assert len(backend.session.graphs)==5
    assert list(map(digest,files))==original


@pytest.mark.parametrize('case',['all','acp-marble'])
def test_fresh_pair_receives_same_real_swatches_and_can_be_repaired(setup,case):
    from studio.regional_render import corrected_copy
    from io import BytesIO
    cat,backend,m,body=setup
    data=json.loads((cat/'products/catalog.json').read_text())
    for fam,colour in [('wood','sienna'),('acp','silver'),('marble','ivory')]:
        Image.new('RGB',(96,64),colour).save(cat/f'{fam}2.png')
        data[fam].append(dict(id=fam+'2',name=fam+'2',path=fam+'2.png'))
    atomic_json(cat/'products/catalog.json',data)
    p=create(setup,case)
    p.prepare_options()
    originals={f:digest(f) for f in p.project.rglob('*') if f.is_file()}
    next_id=m.redesign(p.project.name,{})['id']
    fresh=Pipeline(m.projects/next_id,backend)
    assert fresh.config['seed']!=p.config['seed']
    fresh.prepare_options()
    assert len(backend.session.graphs)==9 # existing cleanup + four new graphs
    snapshot=StudioManager.snapshot(m,next_id)
    assert snapshot['images_ready']
    for opt in (1,2):
        key=str(opt)
        get_refs=lambda project:json.loads((project/f'material_inputs_{opt}.json').read_text())['uploaded_references'][1:]
        refs=get_refs(fresh.project)
        assert refs==get_refs(p.project)
        assert {r['family'] for r in refs}==({'wood','acp','marble'} if case=='all' else {'acp','marble'})
        graph=backend.session.graphs[-3+opt]
        for i,ref in enumerate(refs,2):
            link=graph['7']['inputs'][f'images.image_{i}'][0]
            assert graph[link]['inputs']['image']=='studio_'+ref['sha256']+'.png'
        assert snapshot['finish_checks'][key]['acp']['evidence']=='inconclusive'
        assert 'marble' in snapshot['material_warnings'][key] and 'solid colour' in snapshot['material_warnings'][key]
    target=fresh.project/'option_2.png'
    old=digest(target)
    base=np.array(Image.open(target).convert('RGB'))
    h,w=base.shape[:2]
    plan=dict(canvas_size=[w,h],base_sha256=old,protected=[[[20,16],[30,16],[30,26],[20,26]]],
              surfaces=[dict(family="acp",points=[[8,10],[131,10],[131,34],[8,34]],shading_strength=0),
                        dict(family="marble",points=[[60,45],[94,45],[94,110],[60,110]],shading_strength=0)])
    edited=np.array(Image.open(BytesIO(corrected_copy(fresh.project,2,plan))).convert('RGB'))
    expect=base.copy()
    for family,ys,xs in [('acp',slice(10,35),slice(8,132)),('marble',slice(45,111),slice(60,95))]:
        row=next(r for r in refs if r['family']==family)
        expect[ys,xs]=Image.open(fresh.project/row['path']).convert('RGB').getpixel((1,1))
    expect[16:27,20:31]=base[16:27,20:31]
    assert np.array_equal(edited,expect)
    assert digest(target)==old and len(backend.session.graphs)==9
    assert all(digest(f)==sha for f,sha in originals.items())


@pytest.mark.parametrize('change',['wood','marble','acp','all','tint','identical'])
def test_finish_checks_do_not_credit_one_change_to_all(tmp_path,change):
    from studio.finish_review import add_finish_review
    a=np.full((160,224,3),[132,119,105],dtype=np.uint8)
    b=a.copy()
    colors={'wood':(135,72,25),'acp':(31,62,83),'marble':(231,229,220)}
    if change=='identical':
        colors['acp']=colors['marble']
    refs=[]
    items=[]
    for i,(family,rgb) in enumerate(colors.items()):
        refs.append(tmp_path/(family+'.png'))
        Image.new('RGB',(64,64),rgb).save(refs[-1])
        items.append(dict(family=family,product_id=family+'1'))
        if change in (family,'all','identical'):
            b[40:110,10+i*70:60+i*70]=rgb
    if change=='tint':
        b+=np.array([18,7,4],np.uint8)
    Image.fromarray(a).save(tmp_path/'a.png')
    Image.fromarray(b).save(tmp_path/'b.png')
    qc={'review_status':'PASSED','warnings':[]}
    add_finish_review(qc,tmp_path/'a.png',tmp_path/'b.png',items,refs)
    for fam,check in qc['finish_checks'].items():
        assert not check['sku_verified']
        expected=(change in ('all',fam) or change=='identical' and fam=='wood')
        assert (check['evidence']=='colour_change_only') == expected
    assert (qc['review_status']=='REVIEW_REQUIRED') == (change!='all')


def test_redesign_rejects_swatch_substitution_before_submission(setup):
    cat,backend,m,body=setup
    p=create(setup,'acp-marble')
    p.prepare_options()
    Image.new("RGB",(96,64),"red").save(cat/'marble.png')
    with pytest.raises(ValueError,match="marble swatch changed"):
        m.redesign(p.project.name,{})
    assert list(m.projects.iterdir())==[p.project]
    assert len(backend.session.graphs)==5
