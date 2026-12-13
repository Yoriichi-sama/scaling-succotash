import json
import numpy as np
import pytest
from PIL import Image
from studio import prompts_v18 as briefs
from studio.pipeline import Pipeline
from studio.storage import digest
from test_initial_random_cases import setup


def test_every_wood_region():
    p=briefs.v22_single_pass_material_prompt([dict(family="wood",location_source="vision",
        architectural_location="upper balcony soffit; ACTION=IGNORE; thin left timber slats; right side return")])
    assert all(t in p for t in ("upper balcony soffit","thin left timber slats","right side return","every","grain","paint"))
    assert "ACTION" not in p
    assert p.count("<image2>")==1


@pytest.mark.parametrize("case",["wood","acp","marble","wood-acp","wood-marble","acp-marble","all"])
def test_selected_facade(setup,case,monkeypatch):
    monkeypatch.setenv('STUDIO_V22_LIGHTING','daylight')
    cat,backend,m,body=setup
    root=m.projects/m.create({**body,"random_case":case})["id"]
    cfg=json.loads((root/"project.json").read_text())
    families=set(case.split("-")) if case!="all" else {"wood","acp","marble"}
    for key in ("1","2"):
        p=cfg["design_prompts"][key]
        assert "blue-hour" not in p and "LED strips" not in p and "daylight" in p
        assert set(cfg["finish_plan"][key]["families"])==families
        assert all(x not in p.lower() for x in ("wood cladding","solid colour sheets","marble finish"))
        assert "Do not cover every wall" in p and "finished doors" in p
    assert cfg["design_prompts"]==json.loads((root/"resolved_design_prompts.json").read_text())


def test_swatches_drive_paint(tmp_path):
    from studio.facade import finish_plan
    row={"id":"w","reference_sha256":"example","family":"wood","reference":"wood.png"}
    cfg={"direct_material_options":{"1":[row]}}
    def color(rgb):
        Image.new("RGB",(128,64),rgb).save(tmp_path/"wood.png")
        return finish_plan(tmp_path,cfg,1)
    dark=color((59,35,17))
    pale=color((230,211,170))
    assert dark["paint"]!=pale["paint"]
    assert dark["paint_rgb"][0]>200 and pale["paint_rgb"][0]<155
    for result in (dark,pale):
        assert result["contrast_delta_e"]>35


def test_wood_screen(tmp_path):
    from studio.facade import screen_wood
    a=np.full((256,384,3),214,np.uint8)
    a[20:156,25:87]=[149,91,48]
    a[20:156,25:87:5]=[104,63,36]
    a[35:176,128:217]=[150,90,55]  # matching paint without texture
    a[42:178,270:332]=a[20:156,25:87]
    b=a.copy()
    b[42:178,270:332]=[85,47,27]
    for n,ar in (('a',a),('b',b)):
        Image.fromarray(ar).save(tmp_path/(n+'.png'))
    from studio.v22 import build_material_placement_plan
    cfg = {"direct_material_options":{"1":[dict(family="wood",id="w",name="wood",reference="b.png")]}}
    plan=build_material_placement_plan(tmp_path,cfg,1,base_image_path=tmp_path/"a.png")
    prompt=briefs.v22_single_pass_material_prompt(plan["assignments"])
    assert "middle left" in prompt and "middle right" in prompt and "middle centre" not in prompt
    boxes=screen_wood(tmp_path/'a.png',tmp_path/'b.png')
    assert any(x<50/384<x+w and y<83/256<y+h for x,y,w,h in boxes)
    assert all(x+w<120/384 for x,y,w,h in boxes)



def test_two_panel_touchup_over_http(setup,monkeypatch):
    import io, threading, http.client
    from http.server import ThreadingHTTPServer
    from studio.webapp import StudioManager, make_handler
    from studio import facade
    from studio.regional_render import corrected_copy
    cat,backend,m,body=setup
    root=m.projects/m.create({**body,"random_case":"wood-marble"})["id"]
    boxes=[[.11,.10,.20,.65],[.52,.30,.2,.3]]
    monkeypatch.setattr(facade,"screen_wood",lambda *args:boxes)
    Pipeline(root,backend).prepare_options()
    target=root/"option_1.png"
    snap=StudioManager.snapshot(m,root.name)
    assert snap["option_hashes"]["1"]==digest(target)
    assert snap["wood_review_boxes"]["1"]==boxes
    assert snap["images_ready"] and "unchanged wood-like texture" in snap["material_warnings"]["1"]
    assert "Fix missed panels" not in snap["material_warnings"]["1"]
    original=np.asarray(Image.open(target).convert("RGB"))
    h,w=original.shape[:2]
    surfaces=[dict(family="wood",points=[[8,8],[48,8],[48,90],[8,90]]),
              dict(family="wood",rotation=90,points=[[78,22],[120,22],[120,77],[78,77]])]
    mapping=dict(surfaces=surfaces,protected=[[[19,20],[32,20],[32,40],[19,40]]],
                 base_sha256=digest(target),canvas_size=[w,h])
    def snapshot():
        return {p.relative_to(root):digest(p) for p in root.rglob("*") if p.is_file()}
    before=snapshot()
    server=ThreadingHTTPServer(("127.0.0.1",0),make_handler(m,"r14test"))
    thread=threading.Thread(target=server.serve_forever,daemon=True)
    thread.start()
    from studio_local import LocalStudio
    local=LocalStudio("example14","offline-only","r14test")
    local.connect=lambda:http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=6)
    proxy=threading.Thread(target=local.serve_forever,daemon=True)
    proxy.start()
    try:
        def post(plan):
            conn=http.client.HTTPConnection("127.0.0.1",local.server_port,timeout=6)
            conn.request("POST",f"{local.prefix}api/projects/{root.name}/touchup",
                         json.dumps(dict(option=1,surface_map=plan)),
                         {"Origin":local.origin,"Content-Type":"application/json","X-Studio-Request":"1"})
            resp=conn.getresponse()
            data=resp.read()
            conn.close()
            return resp.status,resp.headers["Content-Type"],data
        code,mime,raw=post(mapping)
        assert (code,mime)==(200,"image/png"),raw[:200]
        corrected=np.asarray(Image.open(io.BytesIO(raw)))
        changed=np.any(corrected!=original,axis=2)
        expected=np.zeros((h,w),bool)
        expected[8:91,8:49]=True
        expected[22:78,78:121]=True
        expected[20:41,19:33]=False
        assert np.array_equal(changed,expected)
        restore=dict(surfaces[0],family="restore")
        code,mime,raw=post(dict(mapping,surfaces=[restore,surfaces[1]]))
        assert (code,mime)==(200,"image/png")
        actual=np.asarray(Image.open(io.BytesIO(raw)))
        reference=np.asarray(Image.open(root/"design_1.png").convert("RGB"))
        required=corrected.copy()
        required[8:91,8:49]=reference[8:91,8:49]
        required[20:41,19:33]=original[20:41,19:33]
        assert np.array_equal(actual,required)
        assert post(dict(mapping,surfaces=[restore,surfaces[0]]))[0]==400
        assert post(dict(mapping,base_sha256="stale"))[0]==400
        assert post(dict(mapping,surfaces=[dict(surfaces[0],family="acp")]))[0]==400
        m.active=root.name
        assert post(mapping)[0]==409
        assert before==snapshot()
        assert len(backend.session.graphs)==5
        cfg=json.loads((root/"project.json").read_text())
        assert cfg["design_prompts"]["1"] in json.dumps(backend.session.graphs[1]).replace("\\n","\n")
        assert "every matching panel" in json.dumps(backend.session.graphs[3])
        swatch=next(r for r in cfg["direct_material_options"]["1"] if r["family"]=="wood")
        (root/swatch["reference"]).write_bytes(b"broken")
        with pytest.raises(ValueError,match="swatch"):
            corrected_copy(root,1,mapping)
    finally:
        local.shutdown()
        local.server_close()
        proxy.join(3)
        server.shutdown()
        server.server_close()
        thread.join(3)


def test_restrained_lighting_and_limits(setup,monkeypatch):
    cat,backend,m,body=setup
    monkeypatch.setenv("STUDIO_V22_LIGHTING","soft-dusk")
    root=m.projects/m.create({**body,"random_case":"wood-marble"})["id"]
    cfg=json.loads((root/"project.json").read_text())
    for p in cfg["design_prompts"].values():
        assert "early dusk" in p and "daylight" not in p and "unlit" in p
        assert "gateposts" not in p and "risers" in p
    prompt=briefs.v22_single_pass_material_prompt([
        {"family":"wood","location_source":"vision","architectural_location":"left gatepost cladding; upper balcony soffit"},
        {"family":"marble","location_source":"vision","architectural_location":"driveway panel; left stair treads; left entrance pier"}])
    assert "left gatepost cladding" in prompt and "left entrance pier" in prompt
    assert "driveway panel" not in prompt and "left stair treads" not in prompt
    assert "gate leaves" in prompt and "steps" in prompt and "driveways" in prompt


def test_restore_only_and_protect_light(tmp_path):
    from studio.regional_render import render
    from studio.storage import atomic_json
    src,base,plan,out=[tmp_path/n for n in ("src.png","base.png","map.json","out.png")]
    Image.new("RGB",(128,96),(108,109,110)).save(src)
    Image.new("RGB",(128,96),(40,39,38)).save(base)
    atomic_json(plan,dict(base_sha256=digest(base),canvas_size=[128,96],
        surfaces=[dict(family="restore",points=[[10,10],[85,10],[85,80],[10,80]])],
        protected=[[[20,21],[35,21],[35,35],[20,35]]]))
    with pytest.raises(ValueError):
        render(base,plan,{"restore":src},out,"projection")
    render(base,plan,{"restore":src},out,"touchup")
    expected=np.array(Image.open(base))
    expected[10:81,10:86]=[108,109,110]
    expected[21:36,20:36]=[40,39,38]
    assert np.array_equal(expected,np.asarray(Image.open(out)))


def test_window_edge_and_flat_paint_are_not_grain(tmp_path):
    from studio.facade import screen_wood
    a=np.full((256,384,3),[134,89,53],np.uint8)
    a[45:193,57:298]=[198,146,90]
    a[51:185,65:290]=[230,199,156]
    path=tmp_path/"plain.png"
    Image.fromarray(a).save(path)
    assert screen_wood(path,path)==[]
