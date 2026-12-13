"""Deterministic CPU checks. Run from the repository root, no product downloads."""
import json
import sys
import tempfile
from pathlib import Path
import cv2
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from studio.candidate_checks import local_displacement
from studio.regional_render import render, rgb
from studio.storage import digest
from studio.quality import evaluate_material_pass


def main():
    matched = 0
    false_alarms = 0
    cases = 0
    for side in (48,63,64,75,80,95,100,127,150):
        mask = np.ones((side,side),bool)
        for seed in range(10):
            rng = np.random.default_rng(seed)
            x = rng.integers(5,200,(side,side+10,3),dtype=np.uint8)
            a = x[:,10:]
            b = x[:,:-10]
            matched += int(local_displacement(a,b,mask)==(10,0))
            other = rng.integers(5,200,a.shape,dtype=np.uint8)
            false_alarms += int(local_displacement(a,other,mask) is not None)
            cases += 1
    demo = ROOT/"examples"/"r11"
    base = demo/"base.png"
    plan = demo/"map.json"
    with tempfile.TemporaryDirectory() as tmp:
        files = {"wood":demo/"sample.png","acp":demo/"control.png"}
        target = render(base,plan,files,Path(tmp)/"test.png","projection")
        a,b = rgb(base),rgb(target)
        mask = np.zeros(a.shape[:2],np.uint8)
        geometry = json.loads(plan.read_text())
        for s in geometry["surfaces"]:
            cv2.fillPoly(mask,[np.int32(s["points"])],1)
        for protected in geometry.get("protected",[]):
            cv2.fillPoly(mask,[np.int32(protected)],0)
        diff = np.any(a!=b,axis=2)
        outside = int(diff[mask==0].sum())
        summary = dict(shift_trials=cases, exact_10px_detections=matched,
                       unrelated_texture_shift_false_alarms=false_alarms,
                       changed=int(diff.sum()),outside_changed=outside,
                       matches_example_bytes=digest(target)==digest(demo/"filtered.png"),
                       demo_screen=evaluate_material_pass(base,target,base,"example")["warnings"])
        print(json.dumps(summary,indent=2))
        if outside or not diff.any() or matched!=cases or false_alarms:
            raise SystemExit("R12 regression. Review the measurements above.")


if __name__=="__main__":
    main()
