"""Swatch-aware paint planning and advisory checks for repeat timber accents."""
import cv2
import numpy as np
from PIL import Image


# Approximate sRGB design targets. Advisory metadata only. The 2511 prompt has no access to these values.
COLORS = {
    "chalk white": (239,240,235), "soft ivory": (243,237,218),
    "light mineral grey": (193,200,202), "slate grey": (91,107,118),
    "graphite grey": (60,66,72), "muted sage": (127,151,137),
    "soft blue grey": (149,184,200), "warm stone grey": (144,140,131),
    "pale limestone": (229,219,196), "deep olive grey": (90,100,85),
}
PAINTS = {
    "warm-neutral": ("soft ivory","warm stone grey"),
    "cool-neutral": ("chalk white","light mineral grey","slate grey"),
    "earthy": ("pale limestone","deep olive grey"),
    "sage": ("soft ivory","muted sage"),
    "coastal": ("chalk white","soft blue grey"),
    "charcoal": ("graphite grey","warm stone grey"),
    "monochrome": ("chalk white","graphite grey"),
    "auto": ("chalk white","light mineral grey","slate grey"),
}


def lab(rgb):
    return cv2.cvtColor(np.asarray(rgb,dtype=np.float32)/255,cv2.COLOR_RGB2LAB)


def finish_plan(root,cfg,option):
    rows=cfg["direct_material_options"][str(option)]
    plan={"families":[row["family"] for row in rows]}
    sheet=next((r for r in rows if r["family"]=="acp"),None)
    if sheet:
        with Image.open(root/sheet["reference"]) as image:
            rgb=np.array(image.convert("RGB").resize((32,32), Image.Resampling.BOX))
        mid=np.median(rgb,axis=(0,1)).astype(np.uint8)
        h,s,v=map(int,cv2.cvtColor(mid.reshape(1,1,3),cv2.COLOR_RGB2HSV)[0,0])
        if s<28 or v<25:
            shade="near black" if v<45 else "grey" if v<190 else "off-white"
        else:
            hue=next(word for cutoff,word in [(8,"red"),(21,"orange"),(35,"yellow"),(80,"green"),(99,"teal"),(129,"blue"),(155,"purple"),(174,"pink"),(181,"red")] if h<cutoff)
            shade=("dark " if v<108 else "muted " if s<95 else "")+hue
        plan.update(solid_shade=shade,solid_rgb=mid.tolist())
    wood=next((r for r in rows if r["family"]=="wood"),None)
    if wood is None:
        return plan
    with Image.open(root/wood["reference"]) as img:
        sample=lab(img.convert("RGB").resize((48,48), Image.Resampling.BOX)).reshape(-1,3)
    choices=PAINTS.get(cfg.get("palette","auto"),PAINTS["auto"])
    def contrast(name):
        target=lab([[COLORS[name]]])[0,0]
        return float(np.percentile(np.linalg.norm(sample-target,axis=1),10))
    # Prefer the first (usually lighter) compatible finish once contrast is adequate.
    paint=max(choices,key=lambda name:min(contrast(name),42))
    lightness=float(np.median(sample[:,0]))
    tone="pale" if lightness>68 else "dark" if lightness<40 else "mid-tone"
    plan.update(paint=paint,paint_rgb=list(COLORS[paint]),contrast_delta_e=round(contrast(paint),1),
                wood_tone=tone,wood_id=wood["id"],wood_reference=wood["reference_sha256"])
    return plan


def _small(path):
    with Image.open(path) as im:
        size=im.size
        im.thumbnail((1024,1024), Image.Resampling.LANCZOS)
        return np.asarray(im.convert("RGB")),size


def screen_wood(before,after=None):
    """Locate directional warm grain. With a result, restrict to likely unchanged areas."""
    a,size=_small(before)
    if after is not None:
        b,size2=_small(after)
        if size!=size2 or a.shape!=b.shape:
            return []
    h,w=a.shape[:2]
    hue,sat,val=cv2.split(cv2.cvtColor(a,cv2.COLOR_RGB2HSV))
    warm=(hue>=3)&(hue<=27)&(sat>43)&(sat<236)&(val>32)&(val<238)
    gray=cv2.cvtColor(a,cv2.COLOR_RGB2GRAY).astype(np.float32)
    def mean(f):
        return cv2.blur(f.astype(np.float32),(11,11))
    dx,dy=[cv2.Sobel(gray,cv2.CV_32F,*xy,ksize=3,scale=.125) for xy in ((1,0),(0,1))]
    xx,yy,xy=mean(dx*dx),mean(dy*dy),mean(dx*dy)
    coherent=np.hypot(xx-yy,2*xy)>.52*(xx+yy+1)
    # Count alternating peaks and troughs, so a single bright window edge is insufficient.
    residual=gray-cv2.GaussianBlur(gray,(0,0),1.6)
    def repeat(axis):
        prev,nxt=np.roll(residual,1,axis),np.roll(residual,-1,axis)
        peaks=(residual>1.1)&(residual>prev)&(residual>=nxt)
        dips=(residual<-1.1)&(residual<prev)&(residual<=nxt)
        peaks[[0,-1],:]=dips[[0,-1],:]=False
        peaks[:,[0,-1]]=dips[:,[0,-1]]=False
        return np.minimum(cv2.blur(peaks.astype(np.float32),(17,17)),
                          cv2.blur(dips.astype(np.float32),(17,17)))
    repetition=np.maximum(repeat(0),repeat(1))
    internal=mean(warm)>.86
    likely_grain=(repetition>.09)&(((mean(val)<155)&(mean(sat)>62))|(repetition>.157))
    # Require stronger repeated directional detail for neutral and shaded finishes.
    muted = (sat<60) | ((val<45) & (hue<28))
    repeated = muted & (mean(muted)>.9) & (repetition>.145) & (mean(np.abs(residual))>1.8)
    mask=coherent & ((warm & internal & likely_grain) | repeated)
    if after is not None:
        mask &= mean(cv2.absdiff(a,b).mean(axis=2))<12
    mask=cv2.morphologyEx(mask.astype(np.uint8),cv2.MORPH_OPEN,np.ones((5,5),np.uint8))
    mask=cv2.morphologyEx(mask,cv2.MORPH_CLOSE,np.ones((9,5),np.uint8))
    _,_,stats,_=cv2.connectedComponentsWithStats(mask)
    boxes=[]
    for x,y,bw,bh,area in sorted(stats[1:],key=lambda row:-int(row[4])):
        if min(bw,bh)<5 or area<max(75,h*w*.0012) or area<.32*bw*bh or bw*bh>.32*w*h:
            continue
        boxes.append([round(float(n)/den,5) for n,den in zip((x,y,bw,bh),(w,h,w,h))])
        if len(boxes)==8:
            break
    return boxes


HEIGHTS = ("upper", "middle", "lower")
SIDES = ("left", "centre", "right")
POSITIONS = tuple(f"{h} {s}" for h in HEIGHTS for s in SIDES)


def wood_positions(path):
    """Give the model short places to inspect, without claiming semantic recognition."""
    if not path:
        return []
    try:
        boxes = screen_wood(path)
    except (OSError, ValueError, cv2.error):
        return []
    positions = set()
    for x,y,w,h in boxes:
        if w*h < .0007 or max(w,h) < .055:
            continue
        row, col = min(2,int(3*(y+h/2))), min(2,int(3*(x+w/2)))
        positions.add(POSITIONS[row*3 + col])
    return [name for name in POSITIONS if name in positions]

