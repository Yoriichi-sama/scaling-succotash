"""R17 integration checks. All inputs local, all inference simulated."""
import http.client
from http.server import ThreadingHTTPServer
import io
import json
from pathlib import Path
import threading

import cv2
import numpy as np
from PIL import Image
import pytest
import requests

from studio import webapp, wan_pod, showcase
from studio.storage import digest
from studio.wan_quality import prepare_image
from studio_local import LocalStudio
from test_initial_random_cases import setup
from test_wan_r8_quality import Backend


def pair(setup, monkeypatch):
    cat, backend, _, body = setup
    m = webapp.StudioManager(cat.parent, backend_factory=lambda:backend)
    original = backend.session.request
    def textured(method,url,**kw):
        res = original(method,url,**kw)
        i = len(backend.session.graphs)
        if url.endswith('/prompt') and i>=4:
            key = f'{i}.png'
            w,h = Image.open(io.BytesIO(backend.session.outputs[key])).size
            frame = np.random.default_rng(i).integers(35,210,(h,w,3),dtype=np.uint8)
            frame = cv2.GaussianBlur(frame,(3,3),0)
            for x in range(12,w-13,19):
                for y in range(12,h-13,19):
                    cv2.rectangle(frame,(x,y),(x+10,y+10),(20,20,20),2)
            buf = io.BytesIO()
            Image.fromarray(frame).save(buf,format='PNG')
            backend.session.outputs[key] = buf.getvalue()
        return res
    monkeypatch.setattr(backend.session,"request",textured)
    identity = m.create({**body,"random_case":"all"})["id"]
    m.worker.join(25)
    snap = m.snapshot(identity)
    assert not m.active and snap["images_ready"] and not snap["videos"], snap["error"]
    assert len(backend.session.graphs)==5
    return m,backend,snap


def test_real_video_handoff_via_local_launcher(setup,monkeypatch):
    m, backend, snap = pair(setup, monkeypatch)
    identity = snap['id']
    root = m.project(identity)
    hashes = snap['option_hashes']
    assert hashes['1'] != hashes['2']
    originals = {p:digest(p) for p in list(root.glob('*.png')) + [root/'images.zip',root/'project.json']}
    video = Backend()
    monkeypatch.setattr(m,'backend_factory',lambda:video)
    monkeypatch.setattr(wan_pod,'preflight',lambda *_:None)
    monkeypatch.setattr(wan_pod,'prepare_image',lambda a,b:prepare_image(a,b,max_pixels=224*160))
    started, proceed = threading.Event(), threading.Event()
    def wait_for_test():
        started.set()
        assert proceed.wait(15)
    monkeypatch.setattr(m,'prepare_video',wait_for_test)
    with ThreadingHTTPServer(('127.0.0.1',0),webapp.make_handler(m,'fixture')) as worker, LocalStudio(
            "fixture123","local-only-test","fixture") as launcher:
        launcher.connect=lambda:http.client.HTTPConnection('127.0.0.1',worker.server_port,timeout=10)
        pool=[threading.Thread(target=s.serve_forever,daemon=True) for s in (worker,launcher)]
        for t in pool:
            t.start()
        try:
            base=launcher.origin+launcher.prefix
            client=requests.Session()
            client.trust_env=False
            url=base+'api/projects/'+identity+'/video'
            def post(data):
                return client.post(url,json=data,headers={'X-Studio-Request':'1','Origin':launcher.origin},timeout=10)
            payload={'option':2,'source_sha256':hashes['2']}
            for bad in ({},dict(payload,option=True),dict(payload,option=3),dict(payload,option=1),
                        dict(payload,path="original.png"),dict(payload,source_sha256="old")):
                assert post(bad).status_code==400
            assert not started.is_set()
            assert post(payload).status_code==202 and started.wait(5)
            assert post(payload).status_code==409
            assert 'images.zip' in m.snapshot(identity)['files']
            proceed.set()
            m.worker.join(60)
            done=m.snapshot(identity)
            assert done['status']=='complete' and set(done['videos'])=={'2'}, done['error']
            assert len(video.calls)==2
            dest=root/'videos'/('2-'+hashes['2'])
            assert digest(dest/'selected.png')==digest(root/'final_option_2.png')==hashes['2']
            assert all(digest(p)==value for p,value in originals.items())
            receipt=json.loads((dest/'state/video_processing.json').read_bytes())
            assert receipt['frames']==381 and receipt['fps']==24
            link=base+done['videos']['2']['url']
            full=client.get(link,timeout=6)
            assert full.status_code==200 and full.content==(dest/'showcase_combined.mp4').read_bytes()
            partial=client.get(link,headers={'Range':'bytes=4-11'},timeout=6)
            assert partial.status_code==206 and partial.content==full.content[4:12]
            assert partial.headers['Content-Range']==f'bytes 4-11/{len(full.content)}'
            assert client.get(link,headers={'Range':'bytes=999999999-'},timeout=6).status_code==416
            assert post(payload).status_code==202 and not m.active and len(video.calls)==2
            source=root/'final_option_2.png'
            keep=source.read_bytes()
            source.write_bytes((root/'design_2.png').read_bytes())
            assert client.get(link,timeout=6).status_code==404 and not m.snapshot(identity)['videos']
            source.write_bytes(keep)
            (dest/'showcase_combined.mp4').write_bytes(b'corrupt')
            assert client.get(link,timeout=6).status_code==404 and not m.snapshot(identity)['videos']
            assert len(backend.session.graphs)==5
        finally:
            proceed.set()
            for server in (worker,launcher): server.shutdown()
            for t in pool:t.join(4)


def test_video_failure_and_resume_never_reruns_qwen(setup,monkeypatch):
    m,b,s = pair(setup,monkeypatch)
    calls=[]
    def failure(engine,source,folder,**kw):
        calls.append(digest(source))
        raise RuntimeError("Video fixture failure")
    monkeypatch.setattr(wan_pod,"generate",failure)
    identity=s['id']
    m.video(identity,dict(option=1,source_sha256=s['option_hashes']['1']))
    m.worker.join(10)
    m.resume(identity)
    m.worker.join(10)
    after=m.snapshot(identity)
    assert calls==[s['option_hashes']['1']]*2 and len(b.session.graphs)==5
    assert after['images_ready'] and 'images.zip' in after['files'] and after['status']=='failed'
    assert after['operation']=='video' and after['video_option']==1 and not after['videos']


def test_export_retry_does_not_render_again(setup,monkeypatch):
    m,b,s=pair(setup,monkeypatch)
    identity=s["id"]
    with monkeypatch.context() as mp:
        def fail(root): raise OSError('zip failed')
        mp.setattr(webapp,"package_images",fail)
        m.regenerate_materials(identity,{"option":1})
        m.worker.join(20)
        assert m.snapshot(identity)['error']=='zip failed' and len(b.session.graphs)==6
    m.resume(identity)
    m.worker.join(15)
    assert 'images.zip' in m.snapshot(identity)['files'] and len(b.session.graphs)==6


def test_checkpoint_validation_and_lazy_inventory(tmp_path,monkeypatch):
    from scripts import download_models as models
    monkeypatch.setenv("DATA_DIR",str(tmp_path))
    monkeypatch.setenv("SKIP_MODEL_SHA256","1")
    root=tmp_path/'models'
    for spec in json.loads((models.ROOT/'wan/models.json').read_bytes()):
        path=root/spec["folder"]/Path(spec["file"]).name
        path.parent.mkdir(parents=True,exist_ok=True)
        chunk=b'{"tensor":{"dtype":"U8","shape":[1],"data_offsets":[0,1]}}'
        path.write_bytes(len(chunk).to_bytes(8,"little")+chunk+b"x")
    models.main(video=True)
    inv=root/'wan_model_inventory.json'
    assert len(json.loads(inv.read_bytes()))==7 and not (root/'studio_model_inventory.json').exists()
    monkeypatch.setenv("SKIP_MODEL_SHA256","0")
    models.main(video=True)
    assert all(len(row['sha256'])==64 for row in json.loads(inv.read_bytes()).values())
    path.write_bytes(b'x')
    with pytest.raises(RuntimeError,match="truncated checkpoint"):
        models.main(video=True)


def test_graph_matches_packaged_assets():
    from wan.handler import sampling_nodes
    g=wan_pod.graph('selected.png','studio/left/test')
    assert len(sampling_nodes(g))==2
    models=json.loads(Path('wan/models.json').read_bytes())
    names={Path(item['file']).name for item in models}
    assert len(names)==7
    assert all(name in json.dumps(g) for name in names)
    assert g['244']['inputs']['image']=='selected.png'
    assert 'source time of day' in g['135']['inputs']['positive_prompt']
    assert g['541']['inputs']['num_frames']==65 and g['569']['inputs']['value']==8


def test_wan_model_and_scheduler_preflight():
    from studio.wan_native import preflight
    graph = wan_pod.graph('upload.png','studio/test')
    info = {v['class_type']:{} for v in graph.values()}
    class Engine:
        def preflight(self,names):
            assert 'VHS_VideoCombine' in names and 'StudioTelemetryImage' in names
            return info
    picks = [graph[i]['inputs']['lora_0'] for i in ('279','553')]
    info['WanVideoSampler'] = {'input':{'required':{'scheduler':[['dpm++_sde']]}}}
    info['WanVideoLoraSelectMulti'] = {'input':{'optional':{'lora_0':['COMBO',{'options':picks}]}}}
    preflight(Engine(),graph)
    missing=picks.pop()
    with pytest.raises(RuntimeError,match=missing):
        preflight(Engine(),graph)
    picks.append(missing)
    info['WanVideoSampler']['input']['required']['scheduler']=[['other']]
    with pytest.raises(RuntimeError,match='sampler'):
        preflight(Engine(),graph)


def test_wan_setup_is_on_demand(tmp_path,monkeypatch):
    import serverless_handler as server
    calls=[]
    monkeypatch.setattr(server.subprocess,"run",lambda args,**kw:calls.append((args,kw)))
    monkeypatch.setenv("DOWNLOAD_WAN_MODELS","1")
    m=server.ServerlessStudio(tmp_path)
    assert calls==[]
    m.prepare_video()
    assert len(calls)==1 and calls[0][0][-1]=="--wan"
    assert calls[0][1]["timeout"]>0
    monkeypatch.setenv("DOWNLOAD_WAN_MODELS","0")
    m.prepare_video()
    assert len(calls)==1


def test_unrelated_corruption_and_mistyped_finish(setup,monkeypatch):
    from studio import pipeline
    from studio.v22 import regenerate_materials
    cat,backend,m,body=setup
    bad=cat/'products'/'solid'/'bad.png'
    bad.parent.mkdir(exist_ok=True)
    bad.write_bytes(b'invalid')
    for seed in range(8):
        body['preferences']['seed']=seed
        identity=m.create({**body,"selected_skus":{"wood":"wood1","solid":"auto","marble":None}})['id']
        p=pipeline.Pipeline(m.project(identity),backend)
        assert [r["id"] for r in p.config["direct_material_options"]["1"]]==["wood1","acp1"]
    p.prepare_options()
    with pytest.raises(ValueError,match="one product"):
        regenerate_materials(p,selected_skus={"primary_marbe":"typo"})
    assert len(backend.session.graphs)==5

@pytest.mark.parametrize("tamper",["design_1.png","model/design_1.png"])
def test_material_rerender_refuses_changed_base(setup,monkeypatch,tamper):
    from studio.pipeline import Pipeline
    from studio.v22 import regenerate_materials
    m,b,s=pair(setup,monkeypatch)
    root=m.project(s["id"])
    Image.new("RGB",(192,160),"magenta").save(root/tamper)
    with pytest.raises(ValueError,match="changed"):
        regenerate_materials(Pipeline(root,b),option=1)
    assert len(b.session.graphs)==5

def test_design_rejects_invalid_outputs(tmp_path):
    from studio.quality import evaluate_design_acceptance
    rng=np.random.default_rng(0)
    a=rng.integers(0,255,(384,512,3),dtype=np.uint8)
    src,dst=tmp_path/"source.png",tmp_path/"test.png"
    Image.fromarray(a).save(src)
    for b in [np.zeros_like(a),np.full_like(a,255),np.roll(a,40,axis=1),a[:,::-1],a,rng.integers(0,255,a.shape,dtype=np.uint8)]:
        Image.fromarray(b).save(dst)
        assert evaluate_design_acceptance(src,dst,1)["status"]=="FAILED"
