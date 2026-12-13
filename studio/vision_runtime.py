"""Isolated model worker. Cached observations bind images, prompts and worker version."""
import hashlib
import json
import os
import subprocess
import time
import uuid
from pathlib import Path
from .storage import ROOT, atomic_json, digest

GEOMETRY_CHECK = '''Compare Image 1 (original geometry) and Image 2 (edited photograph). Judge permanent architecture, NOT finishes. Paint, cladding texture, surface trim, lights and filling existing openings with appropriate glazing do not constitute structural change. Check silhouette, floor count, roofline, column/beam/slab positions, balconies, door/window locations and dimensions, image angle, viewpoint, zoom and framing. Ignore removed site clutter, props, rods and neighboring buildings. Return JSON only: {"geometry_preserved": true or false or null, "confidence": "high" or "medium" or "low", "issues": [strings]}. Null means unable to tell. Do not infer structural changes simply from different material colors.'''
DESIGN_CHECK = GEOMETRY_CHECK + ''' Also include "fully_finished": true/false/null and "photorealistic": true/false/null. Inspect visible exterior walls, sides, slab edges, soffits, beams, roof edges, entrances, glazing and railings for incomplete finishing, incoherent construction or a raw construction-site appearance. Cosmetic exposed-concrete style is allowed if deliberately finished.'''
DIVERSITY_CHECK = '''Compare the two completed building designs. The structure and camera must remain identical, but the finish composition and architectural detailing should differ. Ignore tiny exposure, grain or lighting changes. Return JSON only: {"near_duplicates": true/false/null, "confidence": "high"/"medium"/"low", "issues": [strings]}. True means essentially the same design; null means uncertain.'''
PRODUCT_CHECK = '''Image 1 is the approved building before this product pass. Image 2 is the proposed composite after the pass. Image 3 is the exact product reference. Image 4 marks the intended target region in red (a diagnostic overlay, not the design). Check only the localized replacement while comparing the whole building. Do NOT approve on mere pixel change. Check product color, grain/vein pattern, sheen and realistic installation scale, joints and seams; exclude text labels on catalogue sheets. Verify geometry, windows, doors, structure, lighting and previous materials remain unchanged. Return JSON only: {"geometry_preserved": true/false/null, "product_matches": true/false/null, "region_correct": true/false/null, "realistic_installation": true/false/null, "confidence": "high"/"medium"/"low", "issues": [strings]}. Null means uncertain. A different plausible wood or marble is not an exact product match.'''


def read(path):
    return json.loads(Path(path).read_text())


def invoke(project, operation, request):
    project = Path(project)
    work = project / 'state' / 'v18_workers'
    work.mkdir(parents=True, exist_ok=True)
    name = operation + '-' + uuid.uuid4().hex
    source, target = work / (name+'.request.json'), work / (name+'.result.json')
    atomic_json(source, request)
    python = Path(os.getenv('QWEN_VL_PYTHON', str(ROOT / '.venv-vl/bin/python')))
    if not python.is_file():
        raise RuntimeError('V18 analysis environment is missing. Run bash setup.sh, then Resume / retry.')
    started = time.monotonic()
    env = dict(os.environ, STUDIO_REPORT_PARENT_PID=str(os.getpid()))
    exit_code = None
    try:
        with (project / 'v18_analysis.log').open('a') as log:
            log.write(json.dumps({'operation':operation,'request':name})+'\n'); log.flush()
            result = subprocess.run([str(python), str(ROOT/'scripts/v18_vision.py'), operation, str(source), str(target)],
                                    stdout=log, stderr=log, env=env, timeout=int(os.getenv('QWEN_VL_TIMEOUT','3600')))
            exit_code = result.returncode
    finally:
        with (project/'gpu_execution.jsonl').open('a') as stream:
            stream.write(json.dumps({'stage': operation, 'request':name, 'seconds': time.monotonic()-started,
                                    'exit_code': exit_code, 'finished':exit_code is not None})+'\n')
    if result.returncode or not target.is_file():
        raise RuntimeError(f'V18 {operation} analysis failed. Completed images are saved; see v18_analysis.log and Resume / retry.')
    return read(target)


def assess(project, key, images, prompt):
    cache = Path(project) / 'state' / (key+'_qc.json')
    fingerprint = hashlib.sha256(json.dumps({'images': [digest(p) for p in images], 'prompt': prompt, 'version': 18},sort_keys=True).encode()).hexdigest()
    if cache.is_file():
        value = read(cache)
        if value.get('fingerprint') == fingerprint:
            return value['assessment']
    result = invoke(project, 'assess', {'images': [str(Path(p).resolve()) for p in images], 'prompt': prompt})
    assessment = result['assessment']
    if not isinstance(assessment.get('issues'),list) or assessment.get('confidence') not in ('high','medium','low'):
        raise RuntimeError('Invalid quality assessment; refusing to approve this stage')
    atomic_json(cache, {'fingerprint': fingerprint, **result})
    return assessment


def assess_many(project, checks):
    """Use one model load for uncached checks; retain individual resume checkpoints."""
    result, pending = {}, []
    for key, images, prompt in checks:
        fingerprint = hashlib.sha256(json.dumps({'images':[digest(p) for p in images], 'prompt':prompt, 'version':18},sort_keys=True).encode()).hexdigest()
        cache = Path(project)/'state'/(key+'_qc.json')
        saved = read(cache) if cache.is_file() else {}
        if saved.get('fingerprint') == fingerprint:
            result[key] = saved['assessment']
        else:
            pending.append((key,cache,fingerprint,{'images':[str(Path(p).resolve()) for p in images],'prompt':prompt}))
    if pending:
        response = invoke(project, 'assess_batch', {'checks':[entry[3] for entry in pending]})
        observations = response['assessments']
        if len(observations) != len(pending): raise RuntimeError('Incomplete quality batch')
        for (key,cache,fingerprint,_), observation in zip(pending, observations):
            if not isinstance(observation.get('issues'),list) or observation.get('confidence') not in ('high','medium','low'):
                raise RuntimeError('Invalid quality assessment; refusing to approve this stage')
            atomic_json(cache, {'fingerprint':fingerprint,'assessment':observation})
            result[key] = observation
    return result


def passed(value, fields):
    return value.get('confidence') in ('medium','high') and all(value.get(key) is True for key in fields)


def overlay(image_path, mask_path, destination):
    import numpy as np
    from PIL import Image
    with Image.open(image_path) as image, Image.open(mask_path) as mask:
        values = np.asarray(image.convert('RGB')).copy()
        selected = np.asarray(mask.convert('L')) > 0
        values[selected] = (values[selected]*.55 + np.array([255,0,0])*.45).astype('uint8')
        Image.fromarray(values).save(destination)
