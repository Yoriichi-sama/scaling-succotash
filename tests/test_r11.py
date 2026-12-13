import json
import numpy as np
import pytest
from PIL import Image
from studio.regional_render import render, polygon
from studio.storage import digest, gpu_lock
from studio.webapp import StudioManager
from studio.pipeline import Pipeline
from studio.material_contract import request_identity
import test_v22


@pytest.mark.parametrize("points",[
    [[0,0],[63.9,0],[63,50],[1,40]],
    [[0,0],[40,40],[0,45],[30,0]],
    [[0,0],[0,0],[40,30],[0,40]]])
def test_invalid_polygon(points):
    with pytest.raises(ValueError):
        polygon(points,64,64)


def test_nested_lock(tmp_path):
    with gpu_lock(tmp_path):
        with pytest.raises(RuntimeError), gpu_lock(tmp_path):
            pass


def test_identity(tmp_path,monkeypatch):
    cfg={"stage_seeds":{"option_1":7}}
    a=request_identity(tmp_path,cfg,1)
    cfg["stage_seeds"]["option_1"]=8
    b=request_identity(tmp_path,cfg,1)
    assert a["seed"]==7 and b["seed"]==8
    monkeypatch.setenv("STUDIO_MATERIAL_REF_MAX_DIM","512")
    assert b!=request_identity(tmp_path,cfg,1)


@pytest.mark.parametrize("case",["adjacent","overlap","unrelated","shift","missing"])
def test_geometry(tmp_path,case):
    a=tmp_path/'a.png'
    b=tmp_path/'b.png'
    c=tmp_path/'c.png'
    plan=tmp_path/'plan.json'
    target=tmp_path/'result.png'
    base=np.random.default_rng(21).integers(0,190,(64,64,3),dtype=np.uint8)
    Image.fromarray(base).save(a)
    Image.new("RGB",(64,64),"red").save(b)
    Image.new("RGB",(64,64),"blue").save(c)
    x=29 if case=="overlap" else 30
    shapes=[dict(family="wood",points=[[1,1],[30,1],[30,40],[1,40]],shading_strength=0),
            dict(family="acp",points=[[x,1],[55,1],[55,40],[x,40]],shading_strength=0)]
    sources={"wood":b,"acp":c}
    mode="projection"
    if case in ("unrelated","shift","missing"):
        shapes.pop()
        if case!="missing":
            sources.pop("acp")
            mode="candidate"
    if case=="shift":
        Image.fromarray(np.roll(base,4,axis=0)).save(b)
    plan.write_text(json.dumps(dict(canvas_size=[64,64],base_sha256=digest(a),surfaces=shapes)))
    if case=="adjacent":
        render(a,plan,sources,target,mode)
        with Image.open(target) as image:
            assert image.getpixel((30,20))==(255,0,0)
            assert image.getpixel((31,20))==(0,0,255)
    else:
        with pytest.raises(ValueError,match={"overlap":"overlapping","missing":"destination"}.get(case,"registration|layout")):
            render(a,plan,sources,target,mode)
        assert not target.exists()


def test_browser_projection_and_rollback():
    t=test_v22.V22Tests(methodName='test_v22_single_pass_50_steps_and_no_sam')
    t.setUp()
    try:
        t.pipeline.prepare_options()
        root=t.project
        mgr=StudioManager(t.root,backend_factory=lambda:t.backend)
        snap=mgr.snapshot(root.name)
        before=len(t.backend.session.graphs)
        with Image.open(root/'design_1.png') as im:
            mapping=dict(base_sha256=snap["design_hashes"]["1"],canvas_size=list(im.size),
                         surfaces=[dict(family="wood",points=[[5,5],[45,5],[45,45],[5,45]])])
        payload=dict(option=1,selected_skus=dict(primary_wood="auto",primary_acp=None,marble=None),surface_map=mapping)
        mgr.regenerate_materials(root.name,payload)
        mgr.worker.join(15)
        result=mgr.snapshot(root.name)
        assert result["status"]=="complete",result["error"]
        assert result["mapped_options"]==["1"]
        assert len(t.backend.session.graphs)==before
        assert (root/"images.zip").exists()
        pipe=Pipeline(root,t.backend)
        assert pipe.verified_option(1) and pipe.verified_option(2)
        old=digest(root/"option_1.png")
        mapping["surfaces"]=[]
        mgr.regenerate_materials(root.name,payload)
        mgr.worker.join(15)
        assert mgr.snapshot(root.name)["error"]
        assert old==digest(root/"option_1.png")
        assert Pipeline(root,t.backend).verified_option(1)
    finally:
        t.doCleanups()
