from studio.candidate_checks import native_warnings
from studio.alignment import align_pixels, describe_shifts
from PIL import Image
import cv2
import numpy as np

def fixture_pair(scale=1):
    rng=np.random.default_rng(45)
    h,w=768*scale,1024*scale
    a=rng.integers(20,230,(h,w,3),dtype=np.uint8)
    a=cv2.GaussianBlur(a,(0,0),1.4*scale)
    for i in range(140):
        x,y=rng.integers(0,w-55),rng.integers(0,h-50)
        cv2.rectangle(a,(x,y),(x+50,y+42),(24,53,70),2*scale)
    mat=np.float32([[.995,0,.7*scale],[0,.998,.2*scale]])
    b=cv2.warpAffine(a,mat,(w,h),borderMode=cv2.BORDER_REPLICATE)
    return a,b

import pytest
from test_initial_random_cases import setup


@pytest.mark.parametrize("scale",[1,2])
def test_scale_change_and_restored_frame(scale):
    a,b=fixture_pair(scale)
    info={}
    notes=native_warnings(Image.fromarray(a),Image.fromarray(b),"opt",alignment=info)
    assert info["kind"]=="framing" and info["exportable"]
    assert info["median_after_px"] < info["median_before_px"]*.4
    assert "4 px left" in notes[0]
    corrected=align_pixels(b,info)
    assert corrected.shape==a.shape
    assert cv2.absdiff(a,corrected).mean()<.35*cv2.absdiff(a,b).mean()


def test_local_movement_is_not_corrected_as_framing():
    a,_=fixture_pair()
    b=a.copy()
    b[224:487,480:722]=a[224:487,473:715]
    info={}
    notes=native_warnings(Image.fromarray(a),Image.fromarray(b),"opt",alignment=info)
    assert info["kind"]=="local" and not info["exportable"]
    assert "7 px right" in notes[0]
    assert info["area"]["x"]>=384
    assert not native_warnings(Image.fromarray(a),Image.fromarray(a),"opt")


def test_conflicting_movement_blocks_export():
    a,b=fixture_pair()
    info=describe_shifts(a,b,[(832,256,-4,-1),(64,128,8,0)],128)
    assert info["kind"]=="local" and not info["exportable"]
    assert info["area"]["dx"]==8
    flat=np.zeros_like(a)
    assert not describe_shifts(flat,flat,[(320,32,4,-1)],128)["exportable"]


def test_aligned_png_through_launcher(setup,monkeypatch):
    import threading,json,http.client,io,base64
    from http.server import ThreadingHTTPServer
    from studio.pipeline import Pipeline
    from studio.webapp import StudioManager,make_handler
    from studio.storage import digest
    from studio_local import LocalStudio
    cat,backend,m,body=setup
    a,b=fixture_pair()
    def png(arr):
        buf=io.BytesIO()
        Image.fromarray(arr).save(buf,format="PNG")
        return buf.getvalue()
    first,second=png(a),png(b)
    body["image"]=base64.b64encode(first).decode()
    orig=backend.session.request
    def load(method,url,**kwargs):
        response=orig(method,url,**kwargs)
        if url.endswith("/prompt"):
            n=len(backend.session.graphs)
            if n in (2,4):
                backend.session.outputs[str(n)+".png"]=second if n==4 else first
        return response
    monkeypatch.setattr(backend.session,"request",load)
    root=m.projects/m.create({**body,"random_case":"wood"})["id"]
    Pipeline(root,backend).prepare_options()
    snap=StudioManager.snapshot(m,root.name)
    assert snap["alignment_options"]==["1"]
    assert "framing shift" in snap["material_warnings"]["1"]
    def files():
        return {f.name:digest(f) for f in root.iterdir() if f.is_file()}
    before=files()
    server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(m,"test"))
    local=LocalStudio("example14","offline-only","test")
    local.connect=lambda:http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=10)
    for s in (server,local):
        threading.Thread(target=s.serve_forever,daemon=True).start()
    try:
        def post(opt,**overrides):
            key=str(opt)
            data={"option":opt,"base_hash":snap["design_hashes"][key],"result_hash":snap["option_hashes"][key],**overrides}
            conn=http.client.HTTPConnection("127.0.0.1",local.server_port,timeout=10)
            conn.request("POST",f"{local.prefix}api/projects/{root.name}/aligned-copy",
                         json.dumps(data),{"Origin":local.origin,"Content-Type":"application/json","X-Studio-Request":"1"})
            resp=conn.getresponse()
            raw=resp.read()
            conn.close()
            return resp.status,resp.headers["Content-Type"],raw
        code,mime,raw=post(1)
        assert (code,mime)==(200,"image/png"),raw[:100]
        restored=np.asarray(Image.open(io.BytesIO(raw)))
        assert cv2.absdiff(restored,a).mean()<.35*cv2.absdiff(a,b).mean()
        assert post(1,base_hash="stale")[0]==400
        assert post(1,result_hash="stale")[0]==400
        assert post(2)[0]==400
        m.active=root.name
        assert post(1)[0]==409
        assert before==files() and len(backend.session.graphs)==5
    finally:
        for s in (local,server):
            s.shutdown()
            s.server_close()



def test_saved_files_cli(tmp_path):
    from check_alignment import main
    a,b=fixture_pair()
    base,result,out=[tmp_path/f for f in ("base.png","candidate.png","aligned.png")]
    Image.fromarray(a).save(base)
    Image.fromarray(b).save(result)
    main([str(base),str(result)])
    assert not out.exists()
    command=[str(base),str(result),"--out",str(out)]
    main(command)
    data=out.read_bytes()
    with pytest.raises(SystemExit):
        main(command)
    assert out.read_bytes()==data
    with pytest.raises(SystemExit):
        main([str(base),str(base),"--out",str(tmp_path/"unneeded.png")])
    assert not (tmp_path/"unneeded.png").exists()
