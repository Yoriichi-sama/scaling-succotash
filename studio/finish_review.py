"""Conservative, CPU-only material checks. Colour support cannot certify an SKU."""
import cv2
import numpy as np
from PIL import Image

from .facade import lab


def sample(path, side):
    with Image.open(path) as image:
        rgb = image.convert("RGB")
        rgb.thumbnail((side, side), Image.Resampling.BOX)
        return np.asarray(rgb, dtype=np.float32)


def inspect_finishes(base, result, assignments, swatches):
    """Look for separate changed patches compatible with each selected swatch.

    Compare changes after removing a whole-frame RGB bias. A pixel cannot count
    towards two finishes. Suppress weak ties and scattered pixel noise. These
    generous thresholds are screening heuristics, not a calibrated detector.
    """
    if not assignments:
        return {}
    a, b = sample(base, 512), sample(result, 512)
    if a.shape != b.shape:
        return {item["family"]: {"evidence":"size_mismatch"} for item in assignments}
    delta = b - a
    bias = np.median(delta, axis=(0,1))
    changed = np.max(np.abs(delta - bias), axis=2) >= 12
    before, after = lab(a), lab(b)
    # Reduce sensitivity to lightness differences in shade.
    def distance(image, colour):
        return np.linalg.norm((image - colour) * np.array([.65,1,1],np.float32),axis=2)

    colours = [np.median(lab(sample(path,48)),axis=(0,1)) for path in swatches]
    scores = [distance(after,c) for c in colours]
    output = {}
    threshold = max(24,round(changed.size * .0008))
    for i, item in enumerate(assignments):
        score = scores[i]
        mask = changed & (score <= 19) & (distance(before,colours[i]) >= score + 4)
        for j, other in enumerate(scores):
            if i != j:
                mask &= score + 3 < other
        # Reject a thin edge displaced by a few pixels or isolated noise.
        patch = cv2.morphologyEx(mask.astype(np.uint8),cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(patch, connectivity=8)
        area = int(stats[1:,cv2.CC_STAT_AREA].max(initial=0))
        # Grounded observations are checked independently, never used as paint masks.
        regions = []
        h,w = patch.shape
        for box in item.get("review_regions",[]):
            if (not isinstance(box,list) or len(box)!=4 or
                    not all(type(n) in (int,float) and 0<=n<=1000 for n in box)):
                continue
            x,y,right,bottom = [round(n*s/1000) for n,s in zip(box,(w,h,w,h))]
            if right<=x or bottom<=y:
                continue
            roi = patch[y:bottom,x:right]
            regions.append(dict(box=box, support_pixels=int(roi.sum()),
                                enough=bool(roi.sum()>=max(9,roi.size*.025))))
        # An isolated strip near the sky or ground is weak evidence without a
        # located facade. Escalate for visual review, never redraw the design.
        edge_only = bool(not regions and area >= threshold and
                         not patch[h//3:h-h//3, :].any())
        supported = area >= threshold and not edge_only and all(r["enough"] for r in regions)
        output[item["family"]] = {
            "region_checks":regions, "outer_band_only":edge_only,
            "evidence": "colour_change_only" if supported else "inconclusive",
            "largest_patch_px": area, "minimum_patch_px":threshold,
            "sample_size":[int(a.shape[1]),int(a.shape[0])],
            "product_id":item["product_id"], "sku_verified":False,
        }
    return output


def add_finish_review(qc, base, result, assignments, swatches):
    checks = inspect_finishes(base, result, assignments, swatches)
    if not checks:
        return
    qc["finish_checks"] = checks
    missing = [name for key,name in (("acp","solid colour sheets"),
                                     ("marble","marble panels"),
                                     ("wood","wood panels"))
               if key in checks and checks[key]["evidence"] != "colour_change_only"]
    if missing:
        qc["review_status"] = "REVIEW_REQUIRED"
        qc.setdefault("warnings",[]).append(
            "Check " + " and ".join(missing) + ". At least one expected area lacks a distinct change towards its swatch. "
            "Similar colours or shadows can hide a match. Compare with the saved base design.")
