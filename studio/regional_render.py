"""Experimental regional renderer. Uses explicit verified pixel-coordinate regions,
not invented masks. No mask is passed to the image model. No automatic retries.
Planar projection preserves source swatch detail but is not a calibrated PBR renderer.
"""
import json, io, shutil, uuid
from PIL import ImageCms
from pathlib import Path
import numpy as np
import cv2
from PIL import Image, ImageOps
from .storage import digest, atomic_json
from .quality import document_layout_warning
from .material_contract import FAMILIES


def rgb(path):
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        if im.info.get("icc_profile"):
            profile = ImageCms.ImageCmsProfile(io.BytesIO(im.info["icc_profile"]))
            im = ImageCms.profileToProfile(im, profile, ImageCms.createProfile("sRGB"), outputMode="RGB")
        return np.asarray(im.convert("RGB")).copy()


def polygon(points, w, h, quad=False):
    if not isinstance(points,(list,tuple,np.ndarray)) or len(points)>256:
        raise ValueError("Invalid polygon")
    p = np.asarray(points, dtype=np.float64)
    if p.ndim != 2 or p.shape[1] != 2 or not 3 <= len(p) <= 256 or (quad and len(p) != 4):
        raise ValueError('Expected a polygon of pixel-coordinate points (four for projection)')
    if not np.isfinite(p).all() or (p < 0).any() or (p[:,0] >= w).any() or (p[:,1] >= h).any():
        raise ValueError('Surface coordinates must lie inside the base image')
    p = np.rint(p).astype(np.int32)
    if (p[:,0] >= w).any() or (p[:,1] >= h).any() or len(set(map(tuple,p))) != len(p):
        raise ValueError("Out of bounds or duplicate vertex after rounding")
    # Reject crossings and non-adjacent touches on the quantized grid.
    def side(a,b,c):
        return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
    edges = list(zip(p.tolist(), np.roll(p,-1,axis=0).tolist()))
    for i,(a,b) in enumerate(edges):
        for j,(c,d) in enumerate(edges[i+2:],i+2):
            if i==0 and j==len(edges)-1:
                continue
            if any(max(a[k],b[k])<min(c[k],d[k]) or max(c[k],d[k])<min(a[k],b[k]) for k in (0,1)):
                continue
            if side(a,b,c)*side(a,b,d)<=0 and side(c,d,a)*side(c,d,b)<=0:
                raise ValueError("Self-intersecting polygon")
    if abs(cv2.contourArea(p)) < 4 or (quad and not cv2.isContourConvex(p)):
        raise ValueError('Degenerate surface or non-convex projection quad')
    if quad:
        # Pixel y increases downwards. Require TL, TR, BR, BL. Rotation is explicit.
        tl,tr,br,bl = p.astype(np.float64)
        right,down = tr+br-tl-bl, bl+br-tl-tr
        right /= np.linalg.norm(right)
        down /= np.linalg.norm(down)
        # Compare all four cyclic starts. Reject near-ties instead of silently
        # rotating an ambiguous diamond. Explicit rotation controls the grain.
        if (cv2.contourArea(p, oriented=True) <= 0 or
                right[0]+down[1] <= abs(down[0]-right[1]) + .01):
            raise ValueError("Order corners clockwise from the top left. Avoid ambiguous diagonal planes.")
        for i in range(4):
            a,b,c = [p[j%4].astype(np.float64) for j in (i,i+1,i+2)]
            width = np.linalg.norm(b-a)
            if width < 4 or abs(side(a,b,c)) / width < 4:
                raise ValueError("Projection needs at least four pixels of edge length and altitude")
    return p


def mask_for(points, w, h, quad=False):
    p = polygon(points, w, h, quad)
    m = np.zeros((h,w), np.uint8)
    cv2.fillPoly(m,[p],1)
    return p, m.astype(bool)


def to_linear(a):
    a = a.astype(np.float32)/255
    return np.where(a <= .04045, a/12.92, ((a+.055)/1.055)**2.4)


def from_linear(a):
    a = np.clip(a,0,1)
    return np.rint(255*np.where(a <= .0031308, a*12.92, 1.055*a**(1/2.4)-.055)).astype(np.uint8)


def project_texture(base, texture, quad, mask, surface):
    h,w = base.shape[:2]
    # UV repeat counts are explicit estimates unless supplied from measured geometry.
    repeats = surface.get('repeats', [1,1])
    if not isinstance(repeats,list) or len(repeats)!=2 or any(type(x) is not int or not 1<=x<=16 for x in repeats):
        raise ValueError('repeats must contain two integers in [1,16]')
    rotation = surface.get('rotation',0)
    if type(rotation) is not int or rotation not in (0,90,180,270):
        raise ValueError('rotation must be 0, 90, 180 or 270')
    tex = np.rot90(texture, rotation//90)
    # Bound memory for large source scans. Tiling is an explicit approximation.
    th,tw = tex.shape[:2]
    scale=min(1,2048/max(th*repeats[1],tw*repeats[0]))
    if scale<1:
        tex=cv2.resize(tex,(max(2,int(tw*scale)),max(2,int(th*scale))),interpolation=cv2.INTER_AREA)
    tile=np.tile(tex,(repeats[1],repeats[0],1))
    # Prefilter minified swatches to avoid aliasing fine grain on narrow panels.
    th,tw=tile.shape[:2]
    if min(th,tw)<2:
        raise ValueError("Texture must span at least two pixels per axis")
    size=(min(tw,2*w),min(th,2*h))
    if size!=(tw,th):
        tile=cv2.resize(tile,size,interpolation=cv2.INTER_AREA)
        tw,th=size
    src=np.float32([[0,0],[tw-1,0],[tw-1,th-1],[0,th-1]])
    H=cv2.getPerspectiveTransform(src,quad.astype(np.float32))
    warped=cv2.warpPerspective(to_linear(tile),H,(w,h),flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    strength=float(surface.get('shading_strength',.65))
    if not 0<=strength<=1:
        raise ValueError('shading_strength must be between 0 and 1')
    # Approximate low-frequency shading from original, excluding pixels outside the edit region.
    luminance=to_linear(base) @ np.float32([.2126,.7152,.0722])
    weights=mask.astype(np.float32)
    sigma=max(2,min(h,w)/80)
    sm=cv2.GaussianBlur(luminance*weights,(0,0),sigma)/np.maximum(cv2.GaussianBlur(weights,(0,0),sigma),1e-5)
    median=max(float(np.median(sm[mask])),.02)
    shade=np.clip(sm/median,.4,1.8)**strength
    return from_linear(warped*shade[:,:,None])


def render(base_path, plan_path, sources, output, mode='candidate'):
    """Render separate candidates or actual swatches. Output PNG is exact outside assigned pixels."""
    base_path,plan_path,output=map(Path,(base_path,plan_path,output))
    if output.with_suffix(".json").exists() or output.suffix.lower() != '.png' or output.exists():
        raise ValueError('Choose a new PNG output (existing results are never overwritten)')
    plan=json.loads(plan_path.read_text())
    if not isinstance(plan,dict) or not isinstance(plan.get("protected",[]),list):
        raise ValueError("Expected a map object with a list of protected regions")
    if plan.get('base_sha256') != digest(base_path):
        raise ValueError('Surface map belongs to a different base image')
    base=rgb(base_path); h,w=base.shape[:2]
    if plan.get('canvas_size') != [w,h]:
        raise ValueError('Surface map canvas mismatch')
    allowed = set(FAMILIES) | ({'restore'} if mode == 'touchup' else set())
    if mode not in ('candidate','projection','touchup') or not sources or set(sources)-allowed:
        raise ValueError('Choose valid material families and renderer mode')
    if not isinstance(plan.get("surfaces"),list) or not 1<=len(plan["surfaces"])<=64 or len(plan.get("protected",[]))>64:
        raise ValueError("Require 1 to 64 surfaces and at most 64 protected polygons")
    protected=np.zeros((h,w),bool)
    for p in plan.get('protected',[]):
        _,m=mask_for(p,w,h); protected |= m
    loaded={}
    for fam,path in sources.items():
        if mode=='candidate' and document_layout_warning(base_path,path):
            raise ValueError(f'{fam} candidate has a document-layout warning; retain it for analysis')
        loaded[fam]=rgb(path)
        if (mode=='candidate' or fam=='restore') and loaded[fam].shape!=base.shape:
            raise ValueError(f'{fam} candidate is not aligned to the base canvas')
    out=base.copy(); used=np.zeros((h,w),bool); coverage={}
    polygons=[]
    owner=np.zeros((h,w),np.uint8)
    masks={f:np.zeros_like(used) for f in sources}
    for surface in plan['surfaces']:
        if not isinstance(surface,dict) or "points" not in surface or not isinstance(surface.get("family"),str):
            raise ValueError("Every surface requires a family and points")
        fam=surface['family']
        if fam not in sources: raise ValueError("Map contains an unselected family")
        quad, m=mask_for(surface['points'],w,h,mode in ('projection','touchup'))
        m &= ~protected
        if not m.any(): raise ValueError(f'{fam} surface is empty after protection')
        if (used&m).any():
            for other in polygons:
                if not (cv2.isContourConvex(quad) and cv2.isContourConvex(other)):
                    raise ValueError("Ambiguous overlap with non-convex polygon")
                if cv2.intersectConvexConvex(quad,other)[0] > 0:
                    raise ValueError("Ambiguous overlapping material regions")
            m &= ~used  # first surface owns a shared edge
            if not m.any():
                raise ValueError("No editable pixels")
        polygons.append(quad)
        masks[fam] |= m
        owner[m]=len(polygons)
        if mode in ("projection","touchup") and fam != "restore":
            x,y,bw,bh=cv2.boundingRect(quad)
            region=np.s_[y:y+bh,x:x+bw]
            local=m[region]
            candidate=project_texture(base[region],loaded[fam],quad-[x,y],local,surface)
            out[region][local]=candidate[local]
        else:
            out[m]=loaded[fam][m]
        used |= m
        coverage[fam]=coverage.get(fam,0)+int(m.sum())
    if set(coverage)!=set(sources):
        raise ValueError('Every selected material requires an explicit valid destination')
    registration = {}
    checks = []
    if mode == "candidate":
        from .candidate_checks import background_offset, screen_surface
        offsets = {}
        for fam, candidate in loaded.items():
            offsets[fam], registration[fam] = background_offset(base,candidate,~masks[fam],fam)
        for index, (surface, points) in enumerate(zip(plan["surfaces"],polygons), 1):
            fam = surface["family"]
            x,y,bw,bh = cv2.boundingRect(points)
            roi = np.s_[y:y+bh,x:x+bw]
            checks.append(screen_surface(base[roi], loaded[fam][roi], owner[roi]==index, offsets[fam], fam))
    changed=np.any(out!=base,axis=2)
    if (changed & ~used).any():
        raise RuntimeError("Outside edit pixels changed")
    output.parent.mkdir(parents=True,exist_ok=True)
    Image.fromarray(out).save(output,format='PNG')
    if not np.array_equal(rgb(output),out):
        raise RuntimeError("PNG round trip failed")
    atomic_json(output.with_suffix('.json'),{'mode':mode,'base_sha256':digest(base_path),'surface_map_sha256':digest(plan_path),
        'sources':{f:digest(p) for f,p in sources.items()},'coverage_pixels':coverage,'registration_outlier_fraction':registration,
        'changed_pixels':{f:int((changed&m).sum()) for f,m in masks.items()},'surface_checks':checks,
        'protected_pixels_changed':int((changed&protected).sum()),
        'outside_edit_pixels_changed':int((changed&~used).sum()),'output_sha256':digest(output),'quality':'unverified_candidate',
        'limitation':'User-supplied region accuracy and candidate alignment are not verified. Projection shading and repeat scale are approximate.'})
    return output


def publish_projection(p, option, mapping, assignments, request, request_fp, plan):
    """Project the selected normalized references on the exported design, without diffusion."""
    from .v18 import aliases
    root = p.project
    attempt = root / "material_attempts" / f"projection_{option}_{uuid.uuid4().hex}"
    attempt.mkdir(parents=True)
    base = attempt / "base.png"
    shutil.copy2(root / f"design_{option}.png", base)
    if digest(base) != request["base"]:
        raise ValueError("Design changed during projection")
    atomic_json(attempt / "map.json", mapping)
    sources = {}
    for item in assignments:
        fam = item["family"]
        if fam not in FAMILIES or fam in sources:
            raise ValueError("One reference per family required")
        src = attempt / f"{fam}.png"
        shutil.copy2(root / item["reference"], src)
        if not any(row["family"]==fam and row["id"]==item["product_id"] and row["sha256"]==digest(src)
                   for row in request["references"]):
            raise ValueError("Reference changed during projection")
        sources[fam] = src
    result = render(base, attempt/"map.json", sources, attempt/"projection.png", "projection")
    report = json.loads(result.with_suffix(".json").read_text())
    target = root / f"option_{option}.png"
    shutil.copy2(result, target)
    raw = p.model_image(target.name)
    if raw != target:
        raw.parent.mkdir(parents=True, exist_ok=True)
        geometry = p.config["geometry"]
        with Image.open(target) as image:
            small = image.resize(tuple(geometry["content_size"]), Image.Resampling.LANCZOS)
            x,y,r,b = geometry["content_box"]
            w,h = geometry["model_size"]
            Image.fromarray(np.pad(np.asarray(small),((y,h-b),(x,w-r),(0,0)),mode="edge")).save(raw)
    shutil.copy2(target,root/f"raw_material_option_{option}.png")
    warnings = ["Projected reference candidate. Review surface boundaries, scale and illumination."]
    metadata = dict(status="unverified_candidate",model="projection",steps=0,request=request,
                    material_request_fingerprint=request_fp,products=assignments,placement_plan=plan,
                    requested_skus=[a["product_id"] for a in assignments],verified_skus=[],
                    conditioned_skus=[],uploaded_references=[],projection=report,
                    attempt_directory=attempt.relative_to(root).as_posix())
    atomic_json(attempt/"inputs.json",metadata)
    atomic_json(root/f"material_inputs_{option}.json",metadata)
    atomic_json(root/f"quality_option_{option}.json",dict(review_status="REVIEW_REQUIRED",
                warnings=warnings,qc=report,sku_verification="unverified"))
    atomic_json(p.state/f"option_{option}.json",dict(status="COMPLETED",sha256=digest(raw),
                export_sha256=digest(target),material_request_fingerprint=request_fp,
                review_status="REVIEW_REQUIRED",execution={"status":"PROJECTED"},
                matches_base_design=not any(report["changed_pixels"].values())))
    aliases(p,target.name,f"final_option_{option}.png")
    p.config.setdefault("option_sources",{})[str(option)] = f"design_{option}"
    atomic_json(root/"project.json",p.config)
    return "REVIEW_REQUIRED", warnings


def corrected_copy(root, option, mapping):
    """Return a separate PNG from a completed candidate without changing project files."""
    import tempfile
    from .material_review import valid_outputs
    if type(option) is not int or option not in (1, 2) or not isinstance(mapping, dict):
        raise ValueError("Choose a finished candidate and mark its panels.")
    surfaces = mapping.get("surfaces")
    if not isinstance(surfaces, list) or not 1 <= len(surfaces) <= 64:
        raise ValueError("Mark between 1 and 64 panels.")
    families = set()
    for region in surfaces:
        if not isinstance(region, dict) or region.get("family") not in (*FAMILIES,"restore"):
            raise ValueError("Unknown panel family.")
        families.add(region["family"])
    cfg = json.loads((root / "project.json").read_text(encoding="utf8"))
    if not valid_outputs(root, cfg, option):
        raise ValueError("The saved result changed or is incomplete. Reload the candidate.")
    rows = {row["family"]: row for row in cfg["direct_material_options"][str(option)]}
    if families - set(rows) - {"restore"}:
        raise ValueError("Use only materials saved with this candidate.")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        base, plan, output = folder/"input.png", folder/"map.json", folder/"corrected.png"
        shutil.copyfile(root/f"option_{option}.png", base)
        atomic_json(plan, mapping)
        sources = {}
        if "restore" in families:
            from .reference_integrity import saved_request
            design = root/f"design_{option}.png"
            if design.is_symlink() or not design.is_file():
                raise ValueError("The base design is unavailable.")
            original = folder/"original.png"
            shutil.copyfile(design, original)
            if digest(original) != saved_request(root, option)["base"]:
                raise ValueError("The base design changed. Reload the project.")
            sources["restore"] = original
        for family in families - {"restore"}:
            row = rows[family]
            source = root/row["reference"]
            if source.is_symlink() or source.resolve().parent != root.resolve():
                raise ValueError("Invalid stored swatch.")
            path = folder/f"{family}.png"
            shutil.copyfile(source, path)
            if digest(path) != row["reference_sha256"]:
                raise ValueError("The saved swatch changed. Reload the candidate.")
            sources[family] = path
        render(base, plan, sources, output, "touchup")
        return output.read_bytes()
