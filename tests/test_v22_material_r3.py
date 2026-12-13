from PIL import Image
import numpy as np
from studio import v22, workflows
from studio.images import normalize
from studio.localization import restore_protected_regions


def test_descriptions():
    assert not v22._is_negative_description("Natural marble veins")
    assert not v22._is_negative_description("Laminate panels on balcony")
    assert v22._is_negative_description(None)
    assert v22._is_negative_description("not visible")


def test_low_confidence_absence(tmp_path):
    source = tmp_path / "base.png"
    Image.new("RGB", (64,64)).save(source)
    _, _, _, report = v22.resolve_material_locations(source, vision_analyze_fn=lambda *_: {
        "wood": {"present": False, "confidence": 0.01, "surfaces": []}})
    assert report["families"]["wood"]["status"] == "uncertain"


def test_dynamic_graph():
    g = workflows.v22_material_pass_graph("d.png", ["w.png"], "p", 42, "test", steps=50,
        shift_mode="dynamic", canvas_size=(1280,960), cfg=3.0, negative_prompt="changed gate")
    assert g["9"]["class_type"] == "SamplerCustom"
    assert g["9"]["inputs"]["sigmas"] == ["studio_sigmas", 0]
    assert g["9"]["inputs"]["noise_seed"] == 42


def test_protected_core(tmp_path):
    a, b, c = [tmp_path / n for n in ("a.png", "b.png", "c.png")]
    Image.new("RGB", (64,64), "white").save(a)
    Image.new("RGB", (64,64), "black").save(b)
    result = restore_protected_regions(a,b,c,protected_boxes=[[250,250,750,750]])
    arr = np.asarray(Image.open(c))
    assert (arr[16:48,16:48] == 255).all()
    assert (arr[:16] == 0).all()
    assert result["protected_pixels_restored"] == 1024


def test_material_padding(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_MATERIAL_REF_MAX_DIM", "512")
    a,b = tmp_path/"a.png",tmp_path/"b.png"
    Image.new("RGB", (1000,110), "brown").save(a)
    assert normalize(a,b,material=True) == (512,64)
