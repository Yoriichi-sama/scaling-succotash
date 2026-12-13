"""R15 independent checks of catalogue, prompt coverage, HTTP thumbnails and placement."""
import io
import json
import threading
from http.server import ThreadingHTTPServer
from zipfile import ZipFile
import pytest
import requests
import numpy as np
from PIL import Image
from studio import prompts, prompts_v18, pipeline, webapp, material_batch
from studio.storage import digest,load_active_catalog
from studio.swatch_gallery import gallery,preview
from studio.v22 import regenerate_materials
from scripts.download_products import extract_products_zip
from test_initial_random_cases import setup


def paint(file, colour="red", size=(96,72)):
    file.parent.mkdir(parents=True,exist_ok=True)
    Image.new("RGB",size,colour).save(file,lossless=True)
    return file


def test_every_supported_brief():
    cases=0
    for kind,subs in prompts.BUILDING_SUBTYPES.items():
        for sub in subs:
            cfg=webapp.validate_preferences(dict(building_type=kind,subtype=sub,theme=next(iter(prompts.THEMES[kind]))))
            for key,_,families in material_batch.RANDOM_CASES:
                for option in (1,2):
                    cfg['finish_plan']={str(option):{'families':families}}
                    brief=prompts_v18.v22_design_prompt(cfg,option).lower()
                    assert "completely finished" in brief and "generous painted" in brief
                    assert not any(w in brief for w in ("wood cladding","solid colour sheets","marble finish","entrance pier"))
                    assert brief == prompts_v18.v22_design_prompt(dict(cfg, finish_plan={}),option).lower()
                    assert prompts_v18.USES[kind].lower() in brief
                    if kind!='commercial':assert 'storefront' not in brief
                    cases+=1
    assert cases>=686


def test_catalogue_folder_previews_are_never_originals(tmp_path):
    orig=paint(tmp_path/'products/solid/S-33.png',"blue")
    paint(tmp_path/'products/webp/solid/S-33.webp')
    paint(tmp_path/'products/webp/solid/S-33-2.webp','green')
    paint(tmp_path/'products/webp/solid/orphan.webp')
    paint(tmp_path/'products/wood/Elm.png','brown',(1200,900))
    paint(tmp_path/'products/marble/Ice.png')
    paint(tmp_path/'products/marble/webp/Ice.webp')
    cat=load_active_catalog(tmp_path)
    assert [r["id"] for r in cat["acp"]]==["S-33"]
    assert len(cat["marble"])==1
    def pixels(fam,idx):
        url=items[fam][0]["previews"][idx]
        return Image.open(io.BytesIO(preview(tmp_path,index,url.split('/')[-1][:-5])))
    items,index=gallery(tmp_path,cat)
    assert pixels("acp",0).getpixel((0,0))==(255,0,0)
    assert pixels("acp",1).getpixel((0,0))==(0,128,0)
    assert pixels("wood",0).size==(360,270)
    assert Image.open(orig).getpixel((0,0))==(0,0,255)
    with pytest.raises(FileNotFoundError):preview(tmp_path,index,'foreign')
    paint(orig,"white",(50,46))
    with pytest.raises(FileNotFoundError):pixels("acp",0)


def test_importer_disambiguates_and_rejects_collisions(tmp_path):
    a=paint(tmp_path/'one.png')
    b=paint(tmp_path/'two.png','blue')
    w=paint(tmp_path/'fast.webp')
    z=tmp_path/'catalogue.zip'
    with ZipFile(z,'w') as f:
        f.write(a,'acp-501.png')
        f.write(b,'ACP/Wood/walnut.png')
        f.write(b,'ACP/Marble/m-50.png')
        f.write(w,'webp/solid/acp-501.webp')
        f.write(a,'50-mystery.png')
    assert extract_products_zip(z,tmp_path)==4
    rows=load_active_catalog(tmp_path)
    assert {fam:[r['id'] for r in rs] for fam,rs in rows.items()}==dict(wood=['walnut'],marble=['m-50'],acp=['acp-501'])
    assert extract_products_zip(z,tmp_path)==0
    with ZipFile(z,'w') as f:
        f.write(a,'one/wood/oak.png')
        f.write(b,'two/wood/oak.png')
    with pytest.raises(ValueError,match='Conflicting'):extract_products_zip(z,tmp_path)
    assert not (tmp_path/'products/wood/oak.png').exists()


def test_load_before_photo_http_with_exact_selections(setup):
    cat,backend,m,body=setup
    calls=[]
    def load(refresh=False):
        calls.append(refresh)
        if refresh:
            paint(cat/'products/solid/BLUE.png','blue')
            paint(cat/'products/webp/solid/BLUE.webp','red')
            paint(cat/'products/wood/Birch.png','ivory')
            paint(cat/'products/marble/Frost.png','white')
    m.prepare_catalog=load
    srv=ThreadingHTTPServer(('127.0.0.1',0),webapp.make_handler(m,'private'))
    thread=threading.Thread(target=srv.serve_forever,daemon=True)
    thread.start()
    try:
        base=f'http://127.0.0.1:{srv.server_port}/private/api/'
        def request(path,data):
            return requests.post(base+path,json=data,headers={'X-Studio-Request':'1'},timeout=10)
        assert requests.get(base+'schema',timeout=5).ok and not calls
        schema=request('catalog/load',{}).json()
        row=next(x for x in schema['catalog']['acp'] if x['value']=='BLUE')
        page=requests.get(base[:-4]+'catalog',timeout=5).text
        assert 'Solid Colour' in page and row['previews'][0] in page
        thumb=requests.get(base[:-4]+row['previews'][0],timeout=5)
        assert thumb.headers['Content-Type']=='image/webp'
        assert Image.open(io.BytesIO(thumb.content)).getpixel((0,0))==(255,0,0)
        assert calls==[True] and not backend.session.graphs
        assert requests.get(base+'swatches/'+'0'*32+'.webp',timeout=5).status_code==404
        data=request('projects',{**body,'selected_skus':dict(primary_wood='Birch',primary_acp='BLUE',marble='Frost')})
        assert data.status_code==201,data.text
        p=pipeline.Pipeline(m.projects/data.json()['id'],backend)
        p.prepare_options()
        assert len(backend.session.graphs)==5
        for n in (1,2):
            rows=p.config['direct_material_options'][str(n)]
            assert {r['id'] for r in rows}=={'Birch','BLUE','Frost'}
            solid=next(r for r in rows if r['family']=='acp')
            assert solid['source_sha256']==digest(cat/'products/solid/BLUE.png')
            assert Image.open(p.project/solid['reference']).convert('RGB').getpixel((0,0))==(0,0,255)
            assert 'solid colour sheets' in backend.session.graphs[n+2]['7']['inputs']['prompt']
    finally:
        srv.shutdown();srv.server_close();thread.join(3)


def test_legacy_browser_flag_does_not_stop_delivery(setup):
    cat,backend,m,body=setup
    project=m.create({**body,'guided':True,'random_case':'all'})
    root=m.projects/project["id"]
    m._run(root,dict(operation="images"))
    snap=webapp.StudioManager.snapshot(m,root.name)
    assert not snap["guided"] and snap["images_ready"] and "images.zip" in snap["files"],snap["error"]
    assert len(backend.session.graphs)==5
    assert all(len(snap["selected_skus"][str(n)])==3 for n in (1,2))
    assert not snap["mapped_options"]


def test_legacy_explicit_projection_preserves_pixels(setup):
    # Compatibility for explicit API corrections only. Browser creation always runs both edits.
    cat,backend,m,body=setup
    root=m.projects/m.create({**body,'random_case':'all'})['id']
    m._run(root,dict(operation="images"))
    m.backend_factory=lambda:pytest.fail("GPU requested for projection")
    for n in (1,2):
        base=root/f'design_{n}.png'
        with Image.open(base) as im:
            w,h=im.size
            before=np.array(im.convert('RGB'))
        surfaces=[]
        mask=np.zeros((h,w),bool)
        for j,f in enumerate(('marble','wood','acp')):
            x=10+j*48
            surfaces.append(dict(family=f,points=[[x,10],[x+32,10],[x+32,106],[x,106]]))
            mask[10:107,x:x+33]=True
        plan=dict(base_sha256=digest(base),canvas_size=[w,h],surfaces=surfaces,protected=[[[16,20],[32,20],[32,61],[16,61]]])
        mask[20:62,16:33]=False
        m._run(root,dict(operation='regenerate_materials',option=n,surface_map=plan))
        snap=webapp.StudioManager.snapshot(m,root.name)
        assert snap['status']=='complete',snap['error']
        with Image.open(root/f'option_{n}.png') as im:
            after=np.array(im.convert('RGB'))
        assert np.array_equal(np.any(after!=before,axis=2),mask)
        assert (root/'images.zip').exists()
    assert snap['images_ready']
    assert len(backend.session.graphs)==5


def test_interrupt_preserves_prior_images(setup,monkeypatch):
    cat,backend,m,body=setup
    p=pipeline.Pipeline(m.projects/m.create({**body,'random_case':'wood'})['id'],backend)
    p.prepare_options()
    webapp.package_images(p.project)
    before={f:digest(p.project/f) for f in ['option_1.png','option_2.png','images.zip']}
    def interrupt(*args,**kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(p,'execute',interrupt)
    with pytest.raises(KeyboardInterrupt):regenerate_materials(p,option=1)
    assert all(digest(p.project/f)==sha for f,sha in before.items())

@pytest.mark.parametrize('colour',[(147,91,55),(30,20,13),(126,123,123),(221,207,187)])
def test_audit_muted_grain(tmp_path,colour):
    from studio.facade import screen_wood
    a=np.full((384,512,3),205,np.uint8)
    a[80:300,45:175]=colour
    a[80:300,45:175:5]=np.array(colour)*.65
    path=tmp_path/'grain.png'
    Image.fromarray(a).save(path)
    assert screen_wood(path,path)


def test_audit_cast_inversion_and_small_detail(tmp_path):
    from studio.quality import evaluate_design_acceptance,evaluate_material_pass
    from studio.candidate_checks import native_warnings
    a=np.random.default_rng(18).integers(30,180,(384,512,3),dtype=np.uint8)
    p,q=tmp_path/'a.png',tmp_path/'b.png'
    Image.fromarray(a).save(p)
    for changed in [a+18,210-a,a+np.array([18,7,4],dtype=np.uint8)]:
        Image.fromarray(changed).save(q)
        assert evaluate_design_acceptance(p,q,1)['status']=='FAILED'
    assert evaluate_material_pass(p,q,p,'opt')['review_status']=='REVIEW_REQUIRED'
    a=np.full((768,1024,3),130,np.uint8)
    a[311:330,440:460]=35
    assert native_warnings(Image.fromarray(a),Image.fromarray(np.roll(a,9,axis=1)),'detail')


def test_declined_design_can_open_fresh_round(setup):
    cat,backend,m,body=setup
    p=pipeline.Pipeline(m.projects/m.create({**body,'random_case':'wood'})['id'],backend)
    backend.session.copy_input_ids.add('2')
    with pytest.raises(RuntimeError,match='acceptance'):
        p.prepare_options()
    snap=webapp.StudioManager.snapshot(m,p.project.name)
    assert snap['blocked_designs']==['1'] and snap['can_redesign']
    assert not snap['can_regenerate_materials']
    with pytest.raises(ValueError,match='fresh pair'):
        m.resume(p.project.name)
    assert m.redesign(p.project.name,{})['id']!=p.project.name

def test_distinct_repeats_checked_separately(tmp_path):
    from studio.finish_review import inspect_finishes
    base=paint(tmp_path/'base.png','white',(200,200))
    ref=paint(tmp_path/'red.png','red')
    out=tmp_path/'result.png'
    im=Image.open(base).convert('RGB')
    im.paste('red',(20,20,70,100))
    im.save(out)
    rows=[dict(family='acp',product_id='r',review_regions=[[100,100,350,500],[600,100,850,500]])]
    check=inspect_finishes(base,out,rows,[ref])['acp']
    assert check['evidence']=='inconclusive'
    assert [c['enough'] for c in check['region_checks']]==[True,False]
    im.paste('red',(120,20,170,100))
    im.save(out)
    assert inspect_finishes(base,out,rows,[ref])['acp']['evidence']=='colour_change_only'


def test_solid_alias_and_exact_shade(setup):
    cat,backend,m,body=setup
    paint(cat/'products/solid/blue.png','blue')
    p=pipeline.Pipeline(m.projects/m.create({**body,'selected_skus':dict(solid='blue',wood=None,marble=None)})['id'],backend)
    for opt in ('1','2'):
        assert p.config['finish_plan'][opt]['solid_shade']=='blue'
        assert 'blue finish' not in p.config['design_prompts'][opt]
        assert [r['id'] for r in p.config['direct_material_options'][opt]]==['blue']
    with pytest.raises(ValueError,match='Solid Colour'):
        m.create({**body,'selected_skus':dict(solid='blue',primary_acp='acp1')})

def test_preview_builder_never_overwrites(tmp_path):
    from scripts.build_previews import build
    src=paint(tmp_path/'products/solid/S-11.png','green',(720,480))
    other=paint(tmp_path/'products/marble/M-6.jpg','white')
    supplied=paint(tmp_path/'products/webp/marble/M-6.webp','blue')
    before=[digest(p) for p in (src,other,supplied)]
    assert build(tmp_path)==(1,1)
    assert build(tmp_path)==(0,2)
    assert [digest(p) for p in (src,other,supplied)]==before
    with Image.open(tmp_path/'products/webp/solid/S-11.webp') as im:
        assert im.format=='WEBP' and max(im.size)<=360
