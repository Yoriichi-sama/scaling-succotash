from pathlib import Path
"""Conservative mask partitioning and protected compositing; no GPU dependencies."""
import numpy as np
from PIL import Image, ImageFilter
from scipy.ndimage import label
from .storage import atomic_json, digest

FAMILIES = ('wood', 'marble', 'acp')
PROTECTED = ('paint', 'glass', 'door', 'railing', 'metal', 'sky', 'ground', 'opening', 'roof_boundary', 'balcony_edge', 'concrete')


def partition(candidates, size):
    """Remove ambiguous intersections, protection zones and tiny disconnected pieces."""
    width, height = size
    shape = (height, width)
    protected = np.zeros(shape, bool)
    families = {kind: np.zeros(shape, bool) for kind in FAMILIES}
    for item in candidates:
        mask = np.asarray(item['mask'], dtype=bool)
        if mask.shape != shape:
            raise ValueError('Segmentation must match the design canvas exactly')
        if item['kind'] in PROTECTED:
            protected |= mask
        elif item['kind'] in families and item.get('semantic_verified') is True and item.get('score', 0) >= .45 and item.get('sam_score', 0) >= .88:
            families[item['kind']] |= mask
    overlaps = sum(mask.astype(np.uint8) for mask in families.values()) > 1
    forbidden = protected | overlaps
    roles, notes = [], []
    for kind, mask in families.items():
        # Erode one pixel: only interior target pixels may change; feathering also stays inside.
        mask = np.asarray(Image.fromarray((mask & ~forbidden).astype('uint8') * 255).filter(ImageFilter.MinFilter(3))) > 0
        labels, count = label(mask)
        regions = sorted([(int((labels == i).sum()), i) for i in range(1, count+1)], reverse=True)
        regions = [(n, i) for n, i in regions if n >= max(64, width*height*.0003)]
        if not regions:
            notes.append(f'{kind}: no confidently localized existing region; skipped')
            continue
        # Secondary is a genuinely separate, smaller existing surface. Never carve one out.
        second = regions[1][1] if kind != "marble" and len(regions) > 1 and regions[1][0] < regions[0][0] else None
        primary_ids = [i for _, i in regions if i != second]
        roles.append({'role': 'PRIMARY_' + kind.upper(), 'kind': kind, 'mask': np.isin(labels, primary_ids)})
        if second is not None:
            roles.append({'role': 'SECONDARY_' + kind.upper(), 'kind': kind, 'mask': labels == second})
    return roles, notes


def save_roles(project, option, candidates, size):
    root = project / 'masks' / str(option)
    root.mkdir(parents=True, exist_ok=True)
    roles, notes = partition(candidates, size)
    records = []
    for role in roles:
        path = root / (role['role'].lower()+'.png')
        image = Image.fromarray(role.pop('mask').astype('uint8')*255)
        image.save(path)
        records.append({**role, 'path': str(path.relative_to(project)), 'sha256': digest(path), 'pixels': int(np.count_nonzero(image))})
    return {'roles': records, 'notes': notes, 'size': list(size), 'method': 'GroundingDINO + SAM + Qwen3-VL semantic review'}


def crop_context(image_path, mask_path, destination):
    with Image.open(image_path) as image, Image.open(mask_path) as mask:
        image, mask = image.convert('RGB'), mask.convert('L')
        if image.size != mask.size or not mask.getbbox():
            raise ValueError('Missing or mismatched editing region')
        x0,y0,x1,y1 = mask.getbbox()
        margin = max(48, int(max(x1-x0,y1-y0)*.15))
        box = (max(0,x0-margin), max(0,y0-margin), min(image.width,x1+margin), min(image.height,y1+margin))
        cropped = image.crop(box)
        original_crop_size = list(cropped.size)
        cropped.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        # Pad rather than stretch. Qwen 2.1 native references need multiples of 32.
        padded = Image.new('RGB', (((cropped.width+31)//32)*32, ((cropped.height+31)//32)*32))
        padded.paste(cropped)
        if padded.width > cropped.width:
            padded.paste(cropped.crop((cropped.width-1,0,cropped.width,cropped.height)).resize((padded.width-cropped.width,cropped.height)), (cropped.width,0))
        if padded.height > cropped.height:
            padded.paste(padded.crop((0,cropped.height-1,padded.width,cropped.height)).resize((padded.width,padded.height-cropped.height)), (0,cropped.height))
        padded.save(destination)
        return {'box': list(box), 'crop_size': list(cropped.size), 'original_crop_size': original_crop_size, 'padded_size': list(padded.size)}


def composite(previous, generated_crop, mask_path, context, destination):
    with Image.open(previous) as a, Image.open(generated_crop) as b, Image.open(mask_path) as m:
        a,b,m = a.convert('RGB'),b.convert('RGB'),m.convert('L')
        if list(b.size) != context['padded_size']:
            raise ValueError('Qwen output crop dimensions changed; refusing to warp it back')
        width,height = context['crop_size']
        candidate = a.copy()
        patch = b.crop((0,0,width,height))
        original_size = tuple(context.get('original_crop_size', context['crop_size']))
        if patch.size != original_size:
            patch = patch.resize(original_size, Image.Resampling.LANCZOS)
        candidate.paste(patch, tuple(context['box'][:2]))
        # Blend only inward: no blurred mask pixels can spill onto prior products or architecture.
        alpha = np.asarray(m.filter(ImageFilter.GaussianBlur(.7))).copy()
        alpha[np.asarray(m) == 0] = 0
        output = Image.composite(candidate, a, Image.fromarray(alpha))
        output.save(destination)
        before, after = np.asarray(a), np.asarray(output)
        outside = np.asarray(m) == 0
        if np.any(before[outside] != after[outside]):
            raise ValueError('Protected pixels changed')
        return {'outside_mask_identical': True, 'changed_target_pixels': int(np.any(before != after,axis=2).sum()),
                'source_sha256': digest(previous), 'output_sha256': digest(destination)}


def restore_protected_regions(
    base_path,
    generated_path,
    destination,
    *,
    protected_boxes=None,
    protected_mask_path=None,
    feather_px=2,
):
    """Numerically restore protected regions (gates, doors, windows) from base_path without SAM."""
    with Image.open(base_path) as base_img, Image.open(generated_path) as gen_img:
        base_rgb = base_img.convert('RGB')
        gen_rgb = gen_img.convert('RGB')
        if base_rgb.size != gen_rgb.size:
            raise ValueError('Base and generated images must have identical dimensions')
        w, h = base_rgb.size
        mask = np.zeros((h, w), dtype=np.uint8)

        if protected_mask_path and Path(protected_mask_path).is_file():
            with Image.open(protected_mask_path) as m_img:
                m_arr = np.asarray(m_img.convert('L').resize((w, h), Image.Resampling.NEAREST))
                mask[m_arr > 0] = 255

        for box in (protected_boxes or []):
            if not isinstance(box, (list, tuple)) or len(box) != 4:
                continue
            try:
                x1, y1, x2, y2 = [float(v) for v in box]
            except (TypeError, ValueError):
                continue
            # Support normalized 0..1000 coordinates (studio/scale.py convention) or 0..1
            if not all(np.isfinite([x1, y1, x2, y2])):
                continue
            if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
                continue
            if max(x1, y1, x2, y2) <= 1000.0:
                x1, x2 = (x1 / 1000.0) * w, (x2 / 1000.0) * w
                y1, y2 = (y1 / 1000.0) * h, (y2 / 1000.0) * h
            ix1, iy1 = max(0, int(round(min(x1, x2)))), max(0, int(round(min(y1, y2))))
            ix2, iy2 = min(w, int(round(max(x1, x2)))), min(h, int(round(max(y1, y2))))
            if ix2 > ix1 and iy2 > iy1:
                mask[iy1:iy2, ix1:ix2] = 255

        restored_pixels = int(np.count_nonzero(mask))
        if restored_pixels == 0:
            gen_rgb.save(destination)
            return {'protected_pixels_restored': 0, 'enforced': False}

        alpha_img = Image.fromarray(mask)
        if feather_px and feather_px > 0:
            alpha = np.asarray(alpha_img.filter(ImageFilter.GaussianBlur(feather_px))).copy()
            # Keep restoration strictly inside the protected mask boundary
            alpha[mask == 0] = 0
            alpha[mask > 0] = 255
            alpha_img = Image.fromarray(alpha)

        output = Image.composite(base_rgb, gen_rgb, alpha_img)
        if not np.array_equal(np.asarray(output)[mask > 0], np.asarray(base_rgb)[mask > 0]):
            raise RuntimeError("Protected core restoration mismatch")
        output.save(destination)
        return {'protected_pixels_restored': restored_pixels, 'enforced': True}
