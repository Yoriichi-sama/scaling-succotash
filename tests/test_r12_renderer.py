"""Local candidate screening and projection geometry regressions."""
from PIL import Image
import numpy as np
import pytest
from studio.storage import atomic_json, digest
from studio.regional_render import render, polygon, rgb

Q = [[50,50],[149,50],[149,149],[50,149]]


@pytest.mark.parametrize("points",[
    Q[::-1], Q[1:]+Q[:1],
    [[1,1],[190,1],[190,2],[1,2]],
    [[20,20],[160,160],[159,162],[19,22]],
])
def test_invalid_quad(points):
    with pytest.raises(ValueError):
        polygon(points,200,200,True)


@pytest.mark.parametrize("case",["shift","flat","same","tint","tint_plus_edit","real_edit"])
def test_candidate_screen(tmp_path,case):
    rng=np.random.default_rng(7)
    a=rng.integers(20,210,(200,200,3),dtype=np.uint8)
    b=a.copy()
    roi=np.s_[50:150,50:150]
    if case=="flat":
        b[roi]=[255,0,0]
    if case=="shift":
        b[roi]=a[50:150,40:140]
    if case in ("real_edit","tint_plus_edit"):
        b[roi]=rng.integers(10,130,(100,100,3),dtype=np.uint8)
    if case in ("tint","tint_plus_edit"):
        b+=4
    base=tmp_path/"base.png"
    source=tmp_path/"src.png"
    plan=tmp_path/"plan.json"
    output=tmp_path/"out.png"
    Image.fromarray(a).save(base)
    Image.fromarray(b).save(source)
    atomic_json(plan,dict(base_sha256=digest(base),canvas_size=[200,200],
                          surfaces=[dict(family="wood",points=Q)]))
    def run():
        return render(base,plan,{"wood":source},output,"candidate")
    if case in ("flat","shift","same","tint"):
        with pytest.raises(ValueError, match={"flat":"flat","shift":"displacement","same":"no local change","tint":"no local change"}[case]):
            run()
        assert not output.exists()
    else:
        result=rgb(run())
        assert np.array_equal(result[:50],a[:50])
        assert np.array_equal(result[roi],b[roi])



def test_tilted_quad_cyclic_order():
    q=[[30,20],[140,30],[130,130],[20,120]]
    assert polygon(q,200,200,True).tolist()==q
    for i in (1,2,3):
        with pytest.raises(ValueError,match="clockwise"):
            polygon(q[i:]+q[:i],200,200,True)


@pytest.mark.parametrize("case",["outside_only", "noisy_fill"])
def test_local_counterexamples(case):
    from studio.candidate_checks import screen_surface
    rng=np.random.default_rng(22)
    a=rng.integers(10,221,(64,64,3),dtype=np.uint8)
    b=(a.copy() if case=="outside_only" else
       np.array([240,10,10],dtype=np.uint8)+rng.integers(0,6,a.shape,dtype=np.uint8))
    with pytest.raises(ValueError,match="flat|no local change"):
        screen_surface(a,b,np.ones(a.shape[:2],bool),4 if case=="outside_only" else 0,"wood")


@pytest.mark.parametrize("failure",["flat","exposure","shift"])
def test_native_candidate_quality_warning(tmp_path,failure):
    from studio.quality import evaluate_material_pass
    rng=np.random.default_rng(15)
    a=rng.integers(20,210,(200,200,3),dtype=np.uint8)
    b=a.copy()
    if failure=="flat":
        b[60:110,40:90]=[234,12,12]
    elif failure=="exposure":
        b+=5
    else:
        b[50:150,50:150]=a[50:150,40:140]
    base=tmp_path/"base.png"
    source=tmp_path/"src.png"
    Image.fromarray(a).save(base)
    Image.fromarray(b).save(source)
    qc=evaluate_material_pass(base,source,base,"option_1")
    assert qc["review_status"]=="REVIEW_REQUIRED"
    assert any(failure in w for w in qc["warnings"])



def test_odd_sized_displacements():
    from studio.candidate_checks import local_displacement
    for seed in range(10):
        x=np.random.default_rng(seed).integers(5,200,(75,85,3),dtype=np.uint8)
        assert local_displacement(x[:,10:],x[:,:-10],np.ones((75,75),bool))==(10,0)
