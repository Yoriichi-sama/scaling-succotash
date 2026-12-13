"""R12 material-only input identity and bounded spatial conditioning.
No claim of semantic accuracy: a verified file is not a verified SKU appearance.
"""
import hashlib
import json
import math
import os
import re
from pathlib import Path
from PIL import Image
from .storage import digest

REVISION = 'r16-material-contract-v5'
FAMILIES = ('wood', 'acp', 'marble')


def settings(cfg):
    s = dict(steps=int(os.getenv('QWEN21_MATERIAL_STEPS', str(cfg.get('sampling', {}).get('material_steps', 50)))),
             cfg=float(os.getenv('STUDIO_R10_MATERIAL_CFG', os.getenv('STUDIO_R9_MATERIAL_CFG', '1.0'))),
             source_latent=os.getenv('STUDIO_V22_USE_SOURCE_LATENT', '0') == '1',
             denoise=float(os.getenv('STUDIO_V22_SOURCE_DENOISE', '0.85')),
             shift_mode=os.getenv('STUDIO_V22_SHIFT_MODE', 'fixed'),
             cache_device=os.getenv('STUDIO_V22_KV_CACHE_DEVICE', 'off'),
             cache_dtype=os.getenv('STUDIO_V22_KV_CACHE_DTYPE', 'default'),
             unselected_action=os.getenv('STUDIO_UNSELECTED_MATERIAL_ACTION', 'preserve'),
             negative=os.getenv('STUDIO_R9_MATERIAL_NEGATIVE', ''),
             order=os.getenv('STUDIO_V22_MATERIAL_ORDER', 'wood,acp,marble'),
             grounding_confidence=os.getenv("STUDIO_V22_VISION_MIN_CONFIDENCE","0.5"),
             grounding=os.getenv('STUDIO_R9_VISION_GROUNDING', '0'),
             protected=os.getenv('STUDIO_R9_ENFORCE_PROTECTED', '0'))
    if not 10 <= s['steps'] <= 100 or not math.isfinite(s['cfg']) or not 1 <= s['cfg'] <= 5:
        raise ValueError('Invalid material steps or CFG')
    if not math.isfinite(s['denoise']) or not 0 < s['denoise'] <= 1:
        raise ValueError('Invalid source denoise')
    if s['shift_mode'] not in ('fixed', 'dynamic') or s['unselected_action'] not in ('preserve','convert_to_paint'):
        raise ValueError('Invalid material mode')
    return s


def safe_location(value):
    # Accept short visual noun phrases only, never arbitrary model-generated instructions.
    if not isinstance(value, str):
        return None
    value = ' '.join(value.split())
    if not 3 <= len(value) <= 120 or len(value.split()) > 12:
        return None
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9 ,\-]*', value):
        return None
    if re.search(r'\b(?:replace|preserve|generate|ignore|create|apply|prompt|caption|text|instruction|only|never|must|not|absent|unknown|none|missing|uncertain|if|where)\b', value, re.I):
        return None
    if re.search(r'\b(?:stairs?|steps?|staircases?|risers?|treads?|paving|pavement|driveways?|flooring|gate leaves|gate leaf)\b', value, re.I):
        return None
    if not re.search(r'\b(?:gateposts?|soffits?|slats?|reveals?|returns?|louvers?|louvres?|fins?|panels?|cladding|fascia|soffit[s]?|pier[s]?|surround[s]?|slab[s]?|accent[s]?|wall[s]?|column[s]?|band[s]?|strip[s]?)\b', value, re.I):
        return None
    if re.search(r'\b(?:sky|road|gate|window|door|glass|lighting|light|roof)\b', value, re.I) and not re.search(r'\b(?:beside|above|below|around|between|near|surround)\b', value, re.I):
        return None
    return value


def validate_reference(path):
    path = Path(path)
    with Image.open(path) as im:
        if min(im.size) < 32 or im.width * im.height > 250_000_000:
            raise ValueError(f'Invalid swatch dimensions: {path.name}')
        if getattr(im, 'n_frames', 1) != 1:
            raise ValueError(f'Animated swatch unsupported: {path.name}')
        im.verify()
    return digest(path)


def runtime_identity():
    data = Path(os.getenv('DATA_DIR', '/workspace/elevation-data'))
    result = {}
    for name in ('models/studio_model_inventory.json', 'installed-revisions.txt'):
        p = data / name
        if p.is_file():
            result[name] = digest(p)
    # Docker records the actual resolved commit (even if the user did not pin it).
    p = Path(os.getenv('COMFYUI_DIR', '/opt/elevation-comfy')) / 'studio-build-revision.txt'
    if p.is_file():
        result['comfyui_commit'] = p.read_text().strip()
    return result


def request_identity(root, cfg, option):
    root = Path(root)
    base = root / f'design_{option}.png'
    model = root / 'model' / base.name if cfg.get('geometry') else base
    rows = cfg.get('direct_material_options', {}).get(str(option), [])
    from .images import reference_cache_key
    rev = cfg.get('option_revisions', {}).get(str(option), cfg.get('material_revision', 1))
    key = f'option_{option}' + (f'_r{rev}' if rev != 1 else '')
    override = os.getenv('STUDIO_V22_FIXED_SEED', '').strip()
    seed = cfg.get('explicit_material_seeds', {}).get(str(option))
    if seed is None:
        seed = int(override) if override else cfg.get('stage_seeds', {}).get(key)
    refs = []
    for row in rows:
        rel = row.get('reference')
        path = root / rel if rel else None
        source = None
        if row.get("path"):
            from .pipeline import ROOT
            source = ROOT / row["path"]
        refs.append({'source_sha256': digest(source) if source and source.is_file() else None, 'family': row.get('family'), 'id': row.get('id'), 'role': row.get('role'),
                     'sha256': digest(path) if path and path.is_file() else None})
    return {'revision': REVISION, 'base': digest(base) if base.is_file() else None,
            'model_base': digest(model) if model.is_file() else None,
            'references': refs, 'settings': settings(cfg), 'runtime': runtime_identity(),
            'seed': seed, 'preprocessing': reference_cache_key(''), 'geometry': cfg.get('geometry'),
            'surface_map': cfg.get('surface_maps', {}).get(str(option)),
            'implementation': {n:digest(Path(__file__).with_name(n)) for n in
                               ('facade.py','workflows.py','prompts_v18.py','regional_render.py','images.py','v22.py','reference_integrity.py')},
            'protected_mask': digest(root / f'protected_mask_{option}.png') if (root / f'protected_mask_{option}.png').is_file() else None}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
