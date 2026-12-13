"""Conservative diagnostic checks for supplied candidates. No product recognition."""
import cv2
import numpy as np


def background_offset(base, candidate, stable, family):
    if stable.sum() < max(32, 0.05 * stable.size):
        raise ValueError("Insufficient registration context")
    signed = candidate[stable].astype(np.int16) - base[stable]
    # Correct only a small global exposure offset in the comparison, never in the output.
    offset = int(np.rint(np.median(signed)))
    residual = np.abs(signed - offset)
    outliers = float((residual.max(axis=1) > 12).mean())
    if abs(offset) > 8 or outliers > .02 or residual.mean() > 3:
        raise ValueError(f"{family} failed registration outside mapped surfaces")
    return offset, outliers


def local_displacement(before, after, mask):
    # Phase correlation proposes a translation. Confirm it on actual shared pixels
    # so new grain or periodic patterns alone cannot trigger a displacement error.
    h, w = mask.shape
    if min(h,w) < 12 or mask.sum() < 128:
        return None
    x = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY).astype(np.float32)
    y = cv2.cvtColor(after, cv2.COLOR_RGB2GRAY).astype(np.float32)
    x -= x[mask].mean()
    y -= y[mask].mean()
    x[~mask] = y[~mask] = 0
    # Odd DFT sizes can bias the peak by half a pixel.
    size = (2*cv2.getOptimalDFTSize((h+1)//2), 2*cv2.getOptimalDFTSize((w+1)//2))
    padding = ((0,size[0]-h),(0,size[1]-w))
    shift, response = cv2.phaseCorrelate(np.pad(x,padding), np.pad(y,padding))
    if not np.isfinite(shift).all() or response < .12:
        return None
    dx, dy = map(round, shift)
    if max(abs(dx),abs(dy)) < 2 or abs(dx) >= w or abs(dy) >= h:
        return None
    src = np.s_[max(0,-dy):min(h,h-dy), max(0,-dx):min(w,w-dx)]
    dst = np.s_[max(0,dy):min(h,h+dy), max(0,dx):min(w,w+dx)]
    both = mask[src] & mask[dst]
    if both.sum() < max(64, .35*mask.sum()):
        return None
    a,b = x[src][both], y[dst][both]
    if min(a.std(),b.std()) < 4:
        return None
    aligned = float(np.corrcoef(a,b)[0,1])
    original = float(np.corrcoef(x[mask],y[mask])[0,1])
    if aligned > .90 and aligned > original + .12:
        return dx, dy
    return None


def screen_surface(before, after, mask, offset, family):
    a,b = before[mask], after[mask]
    delta = b.astype(np.int16)-a
    raw = np.abs(delta).max(axis=1)
    residual = np.abs(delta-offset).max(axis=1)
    changed = float(((raw>3) & (residual>3)).mean())
    if changed < .005:
        raise ValueError(f"{family}: no local change on a mapped surface")
    if lost_detail(a,b):
        raise ValueError(f"{family}: flat fill erased surface detail")
    shift = local_displacement(before, after, mask)
    if shift:
        raise ValueError(f"{family}: local displacement {shift} pixels")
    return {"family":family, "changed_fraction":changed, "exposure_offset":offset}



def lost_detail(a, b):
    original, result = a.std(axis=0).max(), b.std(axis=0).max()
    return original > 5 and (result < 1.25 or (result < 3 and result < .10 * original))


def native_warnings(base, result, stage, *, alignment=None):
    """Sample at bounded resolution. No known surface labels, so warn rather than discard."""
    from PIL import Image
    a = base.convert("RGB")
    a.thumbnail((1024,1024),Image.Resampling.BOX)
    b = result.convert("RGB").resize(a.size, Image.Resampling.BOX)
    a,b = np.asarray(a), np.asarray(b)
    h,w = a.shape[:2]
    if min(h,w)<24:
        return []
    delta = b.astype(np.int16) - a
    offset = int(np.rint(np.median(delta)))
    if (abs(offset) >= 3 and np.mean(np.abs(delta-offset)<=1) > .995
            and a.reshape(-1,3).std(axis=0).max()>5):
        return [f"{stage}: global exposure change without clear local replacement"]
    rgb_offset = np.median(delta,axis=(0,1))
    if np.max(np.abs(rgb_offset)) >= 3 and np.mean(np.abs(delta-rgb_offset)<=1) > .995:
        return [f"{stage}: uniform colour cast without distinct material changes"]
    warnings = {}
    shifts = []
    side = max(24,min(h,w)//6)
    for y in range(0,h-side+1,max(1,side//2)):
        for x in range(0,w-side+1,max(1,side//2)):
            roi = np.s_[y:y+side,x:x+side]
            local_delta = np.abs(delta[roi])
            # A thin displaced opening can have tiny average error on a large tile.
            if local_delta.mean() < 4 and np.count_nonzero(local_delta.max(axis=2)>24)<64:
                continue
            before,after = a[roi],b[roi]
            if "flat" not in warnings and lost_detail(before.reshape(-1,3),after.reshape(-1,3)):
                warnings["flat"] = f"{stage}: possible flat fill over detail near ({x/w:.0%}, {y/h:.0%})"
            shift = local_displacement(before,after,np.ones((side,side),bool))
            if shift:
                shifts.append((x,y,*shift))
    if shifts:
        from .alignment import describe_shifts, shift_note
        report = describe_shifts(a, b, shifts, side)
        if "flat" in warnings:
            report["exportable"] = False
        if alignment is not None:
            alignment.update(report)
        warnings["shift"] = shift_note(report)
    return list(warnings.values())
