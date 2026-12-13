"""Adversarial regressions. Real PNG data, simulated graph execution."""
import json
from PIL import Image
import pytest
import test_v22
from studio.pipeline import Pipeline
from studio.storage import digest
from studio.v22 import regenerate_materials
from studio.webapp import package_images

WOOD = dict(wood="wood_0.png", acp=None, marble=None)
EMPTY = dict(wood=None, acp=None, marble=None)


@pytest.fixture
def session():
    t = test_v22.V22Tests(methodName="test_v22_single_pass_50_steps_and_no_sam")
    t.setUp()
    try:
        t.pipeline.prepare_options()
        yield t
    finally:
        t.doCleanups()


def project_wood(t, opt=1, selection=WOOD):
    base = t.project / f"design_{opt}.png"
    with Image.open(base) as im:
        mapping = dict(base_sha256=digest(base), canvas_size=list(im.size),
                       surfaces=[dict(family="wood", points=[[5,5],[45,5],[45,45],[5,45]], shading_strength=0)])
    regenerate_materials(t.pipeline, option=opt, selected_skus=selection, surface_map=mapping)


def corrupt(t):
    ref = t.project / t.pipeline.config["direct_material_options"]["1"][0]["reference"]
    Image.new("RGB", (64,64), "magenta").save(ref)
    return ref


@pytest.mark.parametrize("route", ["explicit", "implicit", "resume", "native"])
def test_cache_repaired(session, route):
    t = session
    project_wood(t)
    previous = digest(t.project/"option_1.png")
    ref = corrupt(t)
    assert not t.pipeline.verified_option(1)
    if route == "resume":
        t.pipeline = Pipeline(t.project, t.backend)
        t.pipeline.prepare_options()
    elif route == "native":
        regenerate_materials(t.pipeline, option=1, selected_skus=WOOD)
        log = json.loads((t.project/"material_inputs_1.json").read_text())
        assert log["uploaded_references"][1]["sha256"] == digest(ref)
    else:
        project_wood(t, selection=WOOD if route=="explicit" else None)
    if route != "native":
        assert digest(t.project/"option_1.png") == previous
    with Image.open(ref) as im:
        assert im.getpixel((15,15)) == (30,60,80)
    assert t.pipeline.verified_option(1)


def test_changed_source_rejected(session):
    t = session
    project_wood(t)
    old = digest(t.project/"option_1.png")
    Image.new("RGB",(64,64),"magenta").save(t.root/"wood_0.png")
    with pytest.raises(ValueError, match="source"):
        project_wood(t)
    assert digest(t.project/"option_1.png")==old


def test_corrupt_export_rejected(session):
    t = session
    project_wood(t)
    corrupt(t)
    with pytest.raises(RuntimeError, match="reference"):
        package_images(t.project)



@pytest.mark.parametrize("opt", [1,2])
def test_review_survives_partial_retry_and_resume(session, opt):
    import zipfile
    from studio.webapp import StudioManager
    t = session
    project_wood(t,opt)
    regenerate_materials(t.pipeline,option=3-opt,selected_skus=EMPTY)
    for i in range(2):
        cfg = json.loads((t.project/"project.json").read_text())
        assert cfg["material_status"] == "review_required"
        assert any(f"Design {opt}" in w for w in cfg["quality_warnings"])
        snap = StudioManager(t.root, backend_factory=lambda:t.backend).snapshot(t.project.name)
        assert snap["material_warnings"][str(opt)]
        with zipfile.ZipFile(package_images(t.project)) as z:
            info = json.loads(z.read(t.project.name+"/project_information.json"))
            assert info["warnings"] == cfg["quality_warnings"]
            assert info["options"][str(opt)]["review"] == "REVIEW_REQUIRED"
        t.pipeline = Pipeline(t.project,t.backend)
        t.pipeline.prepare_options()
    regenerate_materials(t.pipeline,option=opt,selected_skus=EMPTY)
    assert t.pipeline.config["quality_warnings"] == []
    assert t.pipeline.config["material_status"] == "completed"


def test_review_survives_rollback(session):
    t = session
    project_wood(t)
    with pytest.raises(ValueError):
        regenerate_materials(t.pipeline,option=1,selected_skus=WOOD,surface_map={})
    assert t.pipeline.config["material_status"] == "review_required"
    assert t.pipeline.config["last_material_attempt"] == "failed"
    assert t.pipeline.verified_option(1)


def test_review_fails_closed_on_missing_report(session):
    t = session
    (t.project/"quality_option_1.json").unlink()
    t.pipeline.prepare_options()
    assert t.pipeline.config["material_status"] == "review_required"
    assert t.pipeline.config["quality_warnings"]



def test_reject_stale_config(session):
    t = session
    project_wood(t)
    saved = (t.project/"project.json").read_bytes()
    project_wood(t,selection=dict(WOOD,wood="wood_1.png"))
    (t.project/"project.json").write_bytes(saved)
    with pytest.raises(RuntimeError, match="reference"):
        package_images(t.project)


@pytest.mark.parametrize("native", [True,False])
def test_upgrade_preserves_source_identity(session,native):
    t = session
    if native:
        regenerate_materials(t.pipeline, option=1, selected_skus=WOOD)
    else:
        project_wood(t)
    cfg=t.pipeline.config
    cfg.pop("material_sources")
    for rows in cfg["direct_material_options"].values():
        for row in rows:
            row.pop("normalization_key")
            row.pop("source_sha256")
    (t.project/"project.json").write_text(json.dumps(cfg))
    t.pipeline=Pipeline(t.project,t.backend)
    Image.new("RGB",(64,64),"magenta").save(t.root/"wood_0.png")
    with pytest.raises(ValueError,match="source"):
        project_wood(t)


def test_old_archive_unavailable_on_failed_repack(session):
    from studio.webapp import StudioManager
    t = session
    project_wood(t)
    package_images(t.project)
    mgr = StudioManager(t.root,backend_factory=lambda:t.backend)
    assert "images.zip" in mgr.snapshot(t.project.name)["files"]
    ref = t.pipeline.config["direct_material_options"]["2"][0]["reference"]
    Image.new("RGB",(64,64),"magenta").save(t.project/ref)
    project_wood(t,selection=dict(WOOD,wood="wood_1.png"))
    with pytest.raises(RuntimeError):
        package_images(t.project)
    assert "images.zip" not in mgr.snapshot(t.project.name)["files"]



@pytest.mark.parametrize("file",["state/option_1.json","option_1.png","final_option_1.png"])
def test_missing_or_corrupt_candidate_hidden(session,file):
    from studio.webapp import StudioManager
    t = session
    package_images(t.project)
    if file.endswith(".png"):
        Image.new("RGB",(192,160),"magenta").save(t.project/file)
    else:
        (t.project/file).unlink()
    status = StudioManager(t.root,backend_factory=lambda:t.backend).snapshot(t.project.name)
    assert not status["images_ready"]
    assert "images.zip" not in status["files"]
    assert "option_1.png" not in status["files"]
    assert status["material_status"] == "review_required"
    assert status["material_reviews"]["1"]["review"] == "REVIEW_REQUIRED"


def test_export_consistency_when_quality_missing(session):
    import zipfile
    t = session
    (t.project/"quality_option_1.json").unlink()
    with zipfile.ZipFile(package_images(t.project)) as z:
        info = json.loads(z.read(t.project.name+"/project_information.json"))
        detail = json.loads(z.read(t.project.name+"/generation_details.json"))
    assert detail["quality_warnings"] == info["warnings"] != []



@pytest.mark.parametrize("stage",["backup","unlink","write"])
def test_locked_previous_files(session,monkeypatch,stage):
    import shutil
    from pathlib import Path
    from studio import v22
    t=session
    project_wood(t)
    copy, unlink, write = shutil.copy2, Path.unlink, v22.atomic_json
    previous = digest(t.project/"option_1.png")
    failed = []
    def fail():
        failed.append(True)
        raise PermissionError("locked for testing")
    def backup(a,b,*args,**kwargs):
        if Path(a).name=="final_option_1.png" and "previous_materials" in Path(b).parts:
            fail()
        return copy(a,b,*args,**kwargs)
    def remove(path,*args,**kwargs):
        if path == t.project/"final_option_1.png":
            fail()
        return unlink(path,*args,**kwargs)
    def save(path,cfg):
        if path.name=="project.json" and cfg["material_status"]=="in_progress":
            fail()
        return write(path,cfg)
    if stage=="backup":
        monkeypatch.setattr(shutil,"copy2",backup)
    elif stage=="unlink":
        monkeypatch.setattr(Path,"unlink",remove)
    else:
        monkeypatch.setattr(v22,"atomic_json",save)
    with pytest.raises(PermissionError):
        regenerate_materials(t.pipeline,option=1,selected_skus=EMPTY)
    assert failed
    assert digest(t.project/"option_1.png")==previous
    assert t.pipeline.verified_option(1)
    assert Pipeline(t.project,t.backend).verified_option(1)
    assert t.pipeline.config["direct_material_options"]["1"][0]["id"]=="wood_0.png"
