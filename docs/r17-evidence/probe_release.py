"""Run from a clean, extracted R16 root with the test dependencies installed.
Usage: python path/to/probe_r16.py
No network or GPU needed. All mutations use temporary projects and synthetic test data.
"""
from pathlib import Path
import os,json,sys,logging,tempfile,contextlib,io,traceback
sys.path[:0]=[str(Path.cwd()),str(Path('tests').resolve())]
import numpy as np,pytest
from PIL import Image
from studio import pipeline,webapp,quality,material_review,material_contract
from studio.storage import atomic_json, digest,load_active_catalog
from studio.finish_review import add_finish_review
from studio.v22 import regenerate_materials
from test_initial_random_cases import setup
from studio.swatch_gallery import gallery,preview
logging.disable(logging.WARNING)
output={}
def read(p):return json.loads(p.read_text(encoding='utf8'))
def case(fn):
    try:
        with tempfile.TemporaryDirectory() as tmp,pytest.MonkeyPatch.context() as patch,contextlib.redirect_stdout(io.StringIO()):
            for k in os.environ.copy():
                if k.startswith(('STUDIO_','QWEN','DATA_DIR','COMFYUI_')):patch.delenv(k,raising=False)
            patch.setenv('DATA_DIR',tmp)
            root=Path(tmp)
            cat,b,m,body=setup.__wrapped__(root,patch)
            def make(case='all',**kw):
                job={**body,**kw}
                if 'selected_skus' not in kw:job.update(random_case=case)
                path=m.projects/m.create(job)['id']
                return pipeline.Pipeline(path,b)
            def snap(p):return webapp.StudioManager.snapshot(m,p.project.name)
            output[fn.__name__]=fn(root,cat,b,m,body,patch,make,snap)
    except Exception as ex:
        output[fn.__name__]={'error':traceback.format_exc()}
@case
def design_screen(root,cat,b,m,body,patch,make,snap):
    rng=np.random.default_rng(0)
    src=rng.integers(0,255,(384,512,3),dtype=np.uint8)
    records={}
    for k,x in dict(base=src,random=rng.integers(0,255,src.shape,dtype=np.uint8),black=np.zeros_like(src),white=np.full_like(src,255),mirror=src[:,::-1],shift=np.roll(src,40,axis=1),copy=src).items():
        Image.fromarray(x).save(root/(k+'.png'))
        if k!='base':
            records[k]=quality.evaluate_design_acceptance(root/'base.png',root/(k+'.png'),1)['status']
    return records
@case
def wrong_places(root,cat,b,m,body,patch,make,snap):
    # Schematic facade area x=60..450, y=95..335. Patches land in the empty sky.
    a=np.full((384,512,3),[154,192,229],np.uint8)
    a[95:336,60:451]=[223,217,200]
    a[336:,:,:]=[75,75,75]
    for x in [110,330]:a[125:240,x:x+60]=[54,65,70]
    a[203:336,223:289]=[50,60,70]
    image=a.copy()
    refs=[];assign=[]
    for i,(name,colour) in enumerate([('wood',(151,89,35)),('marble',(245,240,235)),('acp',(44,64,47))]):
        f=root/(name+'.png')
        Image.new('RGB',(96,96),colour).save(f)
        refs.append(f)
        assign.append(dict(family=name,product_id=name))
        image[20:52,60+i*156:92+i*156]=colour
    p,q=root/'base.png',root/'out.png'
    Image.fromarray(a).save(p);Image.fromarray(image).save(q)
    qc=quality.evaluate_material_pass(p,q,p,'test',require_change=False)
    from studio.facade import screen_wood
    boxes=screen_wood(p,q)
    add_finish_review(qc,p,q,assign,refs)
    return dict(facade_changed_pixels=int((image[95:336]!=a[95:336]).any(axis=2).sum()),status=qc['review_status'],warnings=qc['warnings'],wood_boxes=len(boxes),checks=qc['finish_checks'])
@case
def bad_engine_outputs(root,cat,b,m,body,patch,make,snap):
    p=make()
    from test_pipeline import png
    original=b.session.request
    def request(method,url,**kw):
        r=original(method,url,**kw)
        if url.endswith('/prompt') and len(b.session.graphs) in (2,3):
            key=str(len(b.session.graphs))+'.png'
            im=Image.open(io.BytesIO(b.session.outputs[key]))
            b.session.outputs[key]=png('black' if key=='2.png' else 'white',im.size)
        return r
    patch.setattr(b.session,'request',request)
    m._run(p.project,dict(operation='images'))
    s=snap(p)
    return dict(graphs=len(b.session.graphs),status=s['status'],error=s['error'],ready=s['images_ready'],zip='images.zip' in s['files'],blocked=s['blocked_designs'],material=s['material_status'],acceptance=[read(p.state/f'design_{i}_acceptance.json')['status'] for i in [1,2]])
@case
def retry_cost(root,cat,b,m,body,patch,make,snap):
    p=make()
    b.session.fail_ids.add('4')
    try:p.prepare_options()
    except Exception as exc:err=str(exc)
    reloaded=pipeline.Pipeline(p.project,b,retry_failed=True)
    reloaded.prepare_options()
    st=read(p.project/'material_inputs_1.json')
    req=read(p.project/st['attempt_directory']/'inputs.json')
    count=len(b.session.graphs)
    valid=reloaded.verified_option(1)
    again=pipeline.Pipeline(p.project,b)
    again.prepare_options()
    return dict(injected=err,actual_seed=req['seed'],fingerprinted_seed=req['request']['seed'],verified_after_retry=valid,jobs_before=count,jobs_after=len(b.session.graphs))
@case
def all_none(root,cat,b,m,body,patch,make,snap):
    p=make()
    p.prepare_options()
    regenerate_materials(p,selected_skus={'wood':None,'acp':None,'marble':None})
    webapp.package_images(p.project)
    s=snap(p)
    return dict(graphs=len(b.session.graphs),ready=s['images_ready'],material=s['material_status'],marked_unchanged=s['unchanged_material_options'],actual_identical=[digest(p.project/f'design_{i}.png')==digest(p.project/f'option_{i}.png') for i in [1,2]],zip='images.zip' in s['files'])
@case
def deleted_live_catalogue(root,cat,b,m,body,patch,make,snap):
    p=make()
    p.prepare_options()
    webapp.package_images(p.project)
    (cat/'wood.png').unlink()
    s=snap(p)
    try:regenerate_materials(p);error=None
    except Exception as exc:error=str(exc)
    return dict(saved_zip_available='images.zip' in s['files'],regeneration_error=error,jobs=len(b.session.graphs))
@case
def bad_swatch(root,cat,b,m,body,patch,make,snap):
    (cat/'products'/'solid').mkdir(exist_ok=True)
    (cat/'products'/'solid'/'bad.png').write_bytes(b'not a swatch')
    s=webapp.questionnaire(m)
    try:make(selected_skus={'wood':None,'acp':'bad','marble':None});err=None
    except Exception as e:err=str(e)
    return dict(visible=[e['value'] for e in s['catalog']['acp']],error=err,graphs=len(b.session.graphs))
@case
def changed_base(root,cat,b,m,body,patch,make,snap):
    p=make()
    p.prepare_options()
    webapp.package_images(p.project)
    base=p.project/'design_1.png'
    Image.new('RGB',Image.open(base).size,'orange').save(base)
    s=snap(p)
    try:regenerate_materials(p,option=1);webapp.package_images(p.project);err=None
    except Exception as e:err=str(e)
    after=snap(p)
    return dict(exposed_before='design_1.png' in s['files'],regen_enabled=s['can_regenerate_materials'],after_error=err,jobs=len(b.session.graphs),after_ready=after['images_ready'],after_zip='images.zip' in after['files'],exposed_after='design_1.png' in after['files'])
@case
def changed_model_base(root,cat,b,m,body,patch,make,snap):
    p=make(); p.prepare_options()
    base=p.project/'model/design_1.png'
    size=Image.open(base).size
    Image.new('RGB',size,'magenta').save(base)
    try:regenerate_materials(p,option=1);webapp.package_images(p.project);err=None
    except Exception as e:err=str(e)
    after=snap(p)
    return dict(error=err,jobs=len(b.session.graphs),ready=after['images_ready'],zip='images.zip' in after['files'],altered_uploaded=read(p.project/'material_inputs_1.json')['uploaded_references'][0]['sha256']==digest(base),original_raw_hash_ok=digest(base)==read(p.state/'design_1.json')['sha256'])
@case
def stale_reference(root,cat,b,m,body,patch,make,snap):
    p=make()
    p.prepare_options(); webapp.package_images(p.project)
    ref=p.project/p.config['direct_material_options']['1'][0]['reference']
    ref.write_bytes(b'corrupt')
    s=snap(p)
    try:webapp.package_images(p.project);err=None
    except Exception as exc:err=str(exc)
    return dict(snapshot_ready=s['images_ready'],old_archive='images.zip' in s['files'],new_archive_error=err)
@case
def mixed_case(root,cat,b,m,body,patch,make,snap):
    data=read(cat/'products/catalog.json')
    for k in data:
        for i in range(2,12):
            f=cat/f'{k}{i}.png'
            Image.new('RGB',(96,96),(i*15,10,9)).save(f)
            data[k].append(dict(id=k+str(i),path=f.name,name=k+str(i)))
    atomic_json(cat/'products/catalog.json',data)
    p=make(selected_skus=dict(primary_wood='wood1',primary_acp='auto',marble='auto'))
    def rows():return [[r['id'] for r in p.config['direct_material_options'][str(j)]] for j in [1,2]]
    before=rows()
    p.prepare_options()
    regenerate_materials(p,selected_skus=dict(primary_acp='auto'))
    return dict(before=before,after=rows(),graphs=len(b.session.graphs))
@case
def existing_checkpoint(root,cat,b,m,body,patch,make,snap):
    from types import ModuleType
    hub=ModuleType('huggingface_hub')
    hub.HfApi=lambda:None
    def nodownload(*a,**kw):raise RuntimeError('attempted network')
    hub.hf_hub_download=nodownload
    patch.setitem(sys.modules,'huggingface_hub',hub)
    from scripts import download_models as dl
    for item in read(Path('models.json')):
        f=root/'models'/item['folder']/Path(item['file']).name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_bytes(b'x')
    patch.setenv('SKIP_MODEL_SHA256','1')
    try:dl.main()
    except RuntimeError as exc:
        if 'Invalid or truncated checkpoint' not in str(exc):raise
        return dict(accepted=0,reason=str(exc))
    result=read(root/'models/studio_model_inventory.json')
    patch.setenv('SKIP_MODEL_SHA256','0')
    dl.main()
    again=read(root/'models/studio_model_inventory.json')
    return dict(accepted=len(result),hashes=[r['sha256'] for r in result.values()],hashes_after_reenable=[r['sha256'] for r in again.values()])
@case
def preview_collision(root,cat,b,m,body,patch,make,snap):
    main=cat/'products'/'wood'
    webp=cat/'products'/'webp'/'wood'
    for d in (main,webp):d.mkdir(parents=True,exist_ok=True)
    for name,col in (('Oak','red'),('Oak-2','blue')):
        Image.new('RGB',(90,90),col).save(main/(name+'.png'))
        Image.new('RGB',(50,50),col).save(webp/(name+'.webp'),lossless=True)
    items,index=gallery(cat,load_active_catalog(cat))
    def px(sku):
        row=next(i for i in items['wood'] if i['value']==sku)
        return [Image.open(io.BytesIO(preview(cat,index,Path(url).stem))).getpixel((0,0)) for url in row['previews']]
    return dict(oak=px('Oak'),oak_2=px('Oak-2'))
@case
def catalog_choices(root,cat,b,m,body,patch,make,snap):
    (cat/'products'/'solid').mkdir(exist_ok=True)
    (cat/'products'/'solid'/'zbad.png').write_bytes(b'not a swatch')
    out={}
    for key,kw in [('wood',{}),('all',{}),('exact',dict(selected_skus=dict(wood='wood1',acp='acp1',marble='marble1'))),('mixed',dict(selected_skus=dict(wood='wood1',acp='auto',marble='marble1')))]:
        errors=[]
        for i in range(8):
            body['preferences']['seed']=i
            try:make(key,**kw)
            except Exception as e:errors.append([i,type(e).__name__])
        out[key]=errors
    return out
@case
def zip_failure(root,cat,b,m,body,patch,make,snap):
    p=make(); m._run(p.project,dict(operation='images'))
    old=snap(p)
    def package_fail(*args,**kwargs):raise OSError('simulated export failure')
    job=dict(operation='regenerate_materials',option=1,selected_skus={'primary_wood':None})
    with patch.context() as change:
        change.setattr(webapp,'package_images',package_fail)
        m._run(p.project,job)
    fail=snap(p)
    num=len(b.session.graphs)
    patch.setattr(m,'_start',webapp.StudioManager._start.__get__(m))
    m.resume(p.project.name);m.worker.join(20)
    last=snap(p)
    return dict(initial_revision=old['material_revision'],failed_status=fail['status'],still_ready=fail['images_ready'],zip_after_failure='images.zip' in fail['files'],revision_after_failure=fail['material_revision'],jobs_at_failure=num,jobs_after_resume=len(b.session.graphs),last_revision=last['material_revision'],last_zip='images.zip' in last['files'])
@case
def malformed_control(root,cat,b,m,body,patch,make,snap):
    p=make();p.prepare_options()
    before=len(b.session.graphs)
    try:regenerate_materials(p,selected_skus={'primary_marbe':'not_a_key'})
    except ValueError as e:return dict(unknown_key_accepted=False,jobs=len(b.session.graphs)-before,reason=str(e))
    return dict(unknown_key_accepted=True,jobs=len(b.session.graphs)-before)
@case
def interrupted_review(root,cat,b,m,body,patch,make,snap):
    p=make();m._run(p.project,dict(operation='images'))
    old=snap(p)
    (p.project/'quality_option_1.json').unlink()
    now=snap(p)
    m._run(p.project,dict(operation='images',retry=True))
    after=snap(p)
    return dict(ready_before=old['images_ready'],old_zip='images.zip' in now['files'],ready=now['images_ready'],after_zip='images.zip' in after['files'],status=after['material_status'],issues=after['material_warnings']['1'])
@case
def all_none_no_engine(root,cat,b,m,body,patch,make,snap):
    p=make();m._run(p.project,dict(operation='images'))
    def offline():raise RuntimeError('simulated engine unavailable')
    m.backend_factory=offline
    m._run(p.project,dict(operation='regenerate_materials',selected_skus=dict(wood=None,acp=None,marble=None)))
    state=snap(p)
    return dict(status=state['status'],error=state['error'],jobs=len(b.session.graphs))


@case
def unrelated_sheet_seed_sweep(root,cat,b,m,body,patch,make,snap):
    # Write 9 valid Solid Colour swatches in addition to the one valid fixture swatch.
    folder=cat/'products'/'solid';folder.mkdir(exist_ok=True)
    for i in range(9):Image.new('RGB',(96,96),(30,i*23,202)).save(folder/f'S{i}.png')
    bad=folder/'zbad.png'
    bad.write_bytes(b'not an image')
    def sweep():
        errors=[]
        for seed in range(20):
            body['preferences']['seed']=seed
            try:
                p=make(selected_skus=dict(primary_wood='wood1',primary_acp=None,marble=None))
                for rows in p.config['direct_material_options'].values():
                    assert [x['id'] for x in rows]==['wood1']
            except Exception as e:
                if type(e).__name__!='UnidentifiedImageError':raise
                errors.append(seed)
        return errors
    failures=sweep()
    Image.new('RGB',(96,96),(77,48,92)).save(bad)
    return dict(failed_seeds=failures,seeds=20,after_repair=sweep(),submitted=len(b.session.graphs))
@case
def blind_spot_round_trip(root,cat,b,m,body,patch,make,snap):
    # Force material edits solely in the sky band. Fake Comfy handles transport.
    p=make();orig=b.session.request
    def request(method,url,**kw):
        res=orig(method,url,**kw)
        n=len(b.session.graphs)
        if url.endswith('/prompt') and n in (2,3,4,5):
            key=f'{n}.png'
            w,h=Image.open(io.BytesIO(b.session.outputs[key])).size
            frame=np.full((h,w,3),[154,192,229],dtype=np.uint8)
            frame[h//3:h-15,20:w-20,:]=[221,215,191] if n in (2,4) else [160,150,145]
            frame[h//2:h-15,w//3:w//2]=[38,59,69]
            if n>=4:
                for i,name in enumerate(('wood','marble','acp')):
                    frame[8:24,10+50*i:26+50*i]=Image.open(cat/f'{name}.png').getpixel((3,3))
            buf=io.BytesIO()
            Image.fromarray(frame).save(buf,format='PNG');b.session.outputs[key]=buf.getvalue()
        return res
    patch.setattr(b.session,'request',request)
    m._run(p.project,dict(operation='images'))
    s=snap(p)
    def changed(i):
        def arr(name):return np.array(Image.open(p.project/f'{name}_{i}.png').convert('RGB'))
        a=arr('design');d=(a!=arr('option')).any(axis=2)
        return dict(total=int(d.sum()),below_top_third=int(d[len(d)//3:].sum()),size=list(d.shape))
    return dict(graphs=len(b.session.graphs),ready=s['images_ready'],zip='images.zip' in s['files'],review=s['material_status'],warnings=s['quality_warnings'],regions=[changed(i) for i in (1,2)],checks={opt:{k:v['evidence'] for k,v in row.items()} for opt,row in s['finish_checks'].items()})


# Keep machine-specific temporary paths out of the evidence.
import re
for k,v in output.items():
    if isinstance(v,dict) and v.get('error'):
        v['error']=re.sub(r"cannot identify image file .*","cannot identify image file [temporary swatch]",v['error'])
print(json.dumps(output,indent=2))
