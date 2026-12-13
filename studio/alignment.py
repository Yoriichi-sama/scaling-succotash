"""Estimate small framing differences without treating arbitrary edits as movement."""
from io import BytesIO
import json
import cv2
import numpy as np
from PIL import Image


def _tracks(a, b):
    u, v = (cv2.cvtColor(image, cv2.COLOR_RGB2GRAY) for image in (a,b))
    p = cv2.goodFeaturesToTrack(u, 900, 0.005, 8)
    if p is None or len(p) < 60:
        return None
    opts = dict(winSize=(21,21), maxLevel=3)
    q, ok, error = cv2.calcOpticalFlowPyrLK(u, v, p, None, **opts)
    if q is None:
        return None
    r, back, _ = cv2.calcOpticalFlowPyrLK(v, u, q, None, **opts)
    if r is None:
        return None
    valid = ((ok[:,0] == 1) & (back[:,0] == 1) & (error[:,0] < 18)
             & (np.linalg.norm(r[:,0] - p[:,0], axis=1) < .6))
    return p[valid,0], q[valid,0]


def _supported_fit(a, b):
    """Fit the base-to-result transform, validating against excluded landmarks."""
    tracked = _tracks(a, b)
    if tracked is None or len(tracked[0]) < 60:
        return None
    p, q = tracked
    held = np.arange(len(p)) % 4 == 0
    mat, _ = cv2.estimateAffine2D(p[~held], q[~held], ransacReprojThreshold=1.4, refineIters=20)
    if mat is None or not np.isfinite(mat).all():
        return None
    h, w = a.shape[:2]
    residuals = np.linalg.norm(p @ mat[:,:2].T + mat[:,2] - q, axis=1)
    good = residuals < 1.4
    if good.mean() < .85 or good[held].mean() < .85:
        return None
    # One changed wall or a single tree is not adequate registration context.
    halves = (p[:,0] >= w/2).astype(int) + 2*(p[:,1] >= h/2).astype(int)
    if np.bincount(halves[good], minlength=4).min() < 5:
        return None
    if cv2.contourArea(cv2.convexHull(p[good])) < .28*w*h:
        return None
    if np.max(np.abs(mat[:,:2]-np.eye(2))) > .012:
        return None
    corners = np.array([[0,0],[w-1,0],[0,h-1],[w-1,h-1]], dtype=float)
    mapped = corners @ mat[:,:2].T + mat[:,2]
    movement = np.max(np.abs(mapped-corners))
    if not 2.0 <= movement <= min(8, .012*max(w,h)):
        return None
    before = float(np.median(np.linalg.norm(q[held]-p[held], axis=1)))
    after = float(np.median(residuals[held]))
    if before < .85 or after > min(.75, .55*before):
        return None
    spill = np.maximum(-mapped, mapped - [w-1,h-1]).max()
    return dict(matrix=mat.tolist(), tracks=len(p), validation_points=int(held.sum()),
                inlier_fraction=round(float(good.mean()),3),
                median_before_px=round(before,3), median_after_px=round(after,3),
                exportable=bool(spill <= 1.0))


def describe_shifts(a, b, tiles, side):
    """Classify all flagged windows. Disagreement with the global fit stays local."""
    h,w = a.shape[:2]
    try:
        fit = _supported_fit(a,b)
    except cv2.error:
        fit = None
    local = []
    if fit:
        mat = np.asarray(fit["matrix"])
        for x,y,dx,dy in tiles:
            center = np.array([x+(side-1)/2,y+(side-1)/2])
            predicted = mat[:,:2] @ center + mat[:,2] - center
            if np.max(np.abs(predicted-[dx,dy])) > 1.8:
                local.append((x,y,dx,dy))
    else:
        local = tiles
    x,y,dx,dy = max(local or tiles, key=lambda item: item[2]**2+item[3]**2)
    area = dict(x=x, y=y, width=side, height=side, dx=dx, dy=dy)
    report = dict(kind="local" if local else "framing", check_size=[w,h],
                  flagged_windows=len(tiles), area=area, exportable=False)
    if fit and not local:
        report.update(fit)
        report["edge_shift"] = {
            "left": round(float(mat[0,2]+mat[0,1]*(h-1)/2),1),
            "right": round(float((mat[0,0]-1)*(w-1)+mat[0,2]+mat[0,1]*(h-1)/2),1),
        }
    return report


def shift_note(report):
    area = report["area"]
    w,h = report["check_size"]
    x = (area["x"]+area["width"]/2)/w
    y = (area["y"]+area["height"]/2)/h
    region = ("upper","middle","lower")[int(y*3)] + " " + ("left","centre","right")[int(x*3)]
    dx,dy = area["dx"],area["dy"]
    movement = " and ".join(f"{abs(d)} px {direction}" for d,direction in
                    ((dx,"right" if dx>0 else "left"),(dy,"down" if dy>0 else "up")) if d)
    if report["kind"] == "framing" and report["flagged_windows"] > 1:
        return (f"Small framing shift across the image. About {movement} near the {region} "
                f"in the {w} x {h} preview. Compare with the base design.")
    kind = "Small framing shift" if report["kind"] == "framing" else "Possible local shift"
    return (f"{kind} near the {region} ({x:.0%}, {y:.0%}). About {movement} "
            f"in the {w} x {h} preview. Compare with the base design.")


def export_alignment(root, option, base_hash, result_hash):
    """Re-measure the saved pair server-side. The browser cannot supply a transform."""
    from .storage import digest
    from .material_review import valid_outputs
    from .candidate_checks import native_warnings
    if type(option) is not int or option not in (1,2):
        raise ValueError("Choose one completed design.")
    cfg = json.loads((root/"project.json").read_text(encoding="utf8"))
    base = root/f"design_{option}.png"
    result = root/f"option_{option}.png"
    if (base.is_symlink() or result.is_symlink() or not valid_outputs(root,cfg,option)
            or digest(base) != base_hash or digest(result) != result_hash):
        raise ValueError("Saved images changed. Reload this project.")
    with Image.open(base) as first, Image.open(result) as second:
        if first.size != second.size or max(first.size) > 8192 or first.width*first.height > 20000000:
            raise ValueError("Aligned copies require matching images up to 20 megapixels and 8192 px per side.")
        report = {}
        native_warnings(first, second, "check", alignment=report)
        if not report.get("exportable"):
            raise ValueError("A consistent framing shift could not be verified. Keep the original and check the edges.")
        output = align_pixels(np.asarray(second.convert("RGB")), report)
    buffer = BytesIO()
    Image.fromarray(output).save(buffer,format="PNG")
    return buffer.getvalue()


def align_pixels(result, report):
    # Map full-size pixel centres to preview centres, then invert that mapping.
    h,w = result.shape[:2]
    tw,th = report["check_size"]
    sx,sy = tw/w,th/h
    scale = np.array([[sx,0,(sx-1)/2],[0,sy,(sy-1)/2],[0,0,1]],float)
    forward = np.vstack([report["matrix"], [0,0,1]])
    transform = np.linalg.inv(scale) @ forward @ scale
    return cv2.warpAffine(result, transform[:2], (w,h), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)
