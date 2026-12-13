"""Run the working single-image WAN workflow on the Pod's ComfyUI service."""
import json
import hashlib
import os
import shutil
import time
from .wan_quality import (prepare_image, assess_camera_motion, opening_and_seam, final_screen,
                          POLICY, REVISION as QA_REVISION)
from .video_processing import probe, validate
from pathlib import Path

from wan.handler import APP_DIR
from .lightning import run_wan_job
from .storage import atomic_json, digest
from .wan_arc import FPS, LEG_FRAMES, LOOP_FRAMES, NEGATIVE, REVISION, camera_prompt, render_arcs
from .wan_native import preflight
from .workflows import instrument, node

MODE = 'wan22-pod-arc-v2'
PROMPT = camera_prompt('left')
FORWARD_FRAMES = LEG_FRAMES
VIDEO_SETTINGS = {'seconds': 4, 'movement': 'forward-reverse', 'combined_seconds': LOOP_FRAMES / FPS}
# 65 model frames (4n + 1) at 16 FPS = 4.0 seconds per outward WAN clip.
SAMPLING = {
    'width': 832, 'height': 480, 'fps': 16, 'model_frames': 65,
    'seed': 42, 'steps': 8, 'high_steps': 4, 'low_steps': 4, 'context_overlap': 24,
    'forward_frames': FORWARD_FRAMES, 'output_frames': LOOP_FRAMES, 'delivery_fps': FPS,
}


def graph(image, prefix, prompt=PROMPT, negative=NEGATIVE, seed=42, profile=None):
    profile = profile or SAMPLING
    # The worker's optional step overrides target nodes 834/829, absent from this
    # template. Preserve the actual linked sampler schedule (nodes 569 and 575).
    g = json.loads((APP_DIR / 'new_Wan22_api.json').read_bytes())
    g['244']['inputs']['image'] = image
    g['135']['inputs'].update(positive_prompt=prompt, negative_prompt=negative)
    g['235']['inputs']['value'] = profile['width']
    g['236']['inputs']['value'] = profile['height']
    g['541']['inputs']['num_frames'] = profile['model_frames']
    g['498']['inputs'].update(context_frames=profile['model_frames'], context_overlap=profile['context_overlap'])
    g['569']['inputs']['value'] = profile['steps']
    g['575']['inputs']['value'] = profile['high_steps']
    g['220']['inputs']['seed'] = seed
    g['540']['inputs'].update(seed=seed, cfg=2.0)
    g['131']['inputs']['filename_prefix'] = prefix
    # Use the wrapper installed by V21.5. The worker starts with zero swapped blocks.
    g['525'] = node('WanVideoBlockSwap', blocks_to_swap=0, offload_img_emb=False, offload_txt_emb=False)
    for key in ('122', '549'):
        g[key]['inputs']['attention_mode'] = os.getenv('ATTENTION_MODE', 'sdpa')
    instrument(g, '244', '131', prefix, seed)
    return g


def read_state(path):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def atomic_copy(source, destination):
    destination = Path(destination)
    temp = destination.with_suffix(destination.suffix + '.part')
    try:
        shutil.copy2(source, temp)
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def verified_video(root, source=None):
    """Verify publication receipt and selected-image identity, not semantic correctness."""
    root = Path(root)
    state = read_state(root / 'state/video_processing.json')
    path = root / 'showcase_combined.mp4'
    return (state.get('status') == 'COMPLETED' and state.get('processing_revision') == REVISION
            and state.get('quality_revision') == QA_REVISION and path.is_file()
            and state.get('sha256') == digest(path)
            and (source is None or (Path(source).is_file() and state.get('source_sha256') == digest(source))))


def generate(backend, image, root, prompt=None, negative=NEGATIVE, retry_failed=False, progress=print):
    """Screen each raw arc, retry once per direction, then screen and publish the loop."""
    for tool in ('ffmpeg', 'ffprobe'):
        if not shutil.which(tool):
            raise ValueError(f'{tool} must be on PATH to generate a WAN showcase')
    root, image = Path(root), Path(image)
    (root / 'state').mkdir(parents=True, exist_ok=True)
    prepared = root / 'state' / 'wan_input.png'
    try:
        framing = prepare_image(image, prepared)
    except Exception as exc:
        atomic_json(root/'state/video_processing.json',{'status':'REVIEW_REQUIRED','error':'Invalid source: '+str(exc)})
        raise
    profile = {**SAMPLING, 'width':framing['width'], 'height':framing['height']}
    prompts = {d:camera_prompt(d) for d in ('left','right')}
    if prompt and prompt != PROMPT:
        prompts = {d:brief + '\nAdditional scene styling only (do not override camera or preservation): ' + prompt for d,brief in prompts.items()}
    template = APP_DIR / 'new_Wan22_api.json'
    request = {'revision':REVISION, 'quality_revision':QA_REVISION, 'quality_policy':POLICY,
               'source_sha256':digest(image), 'prepared_sha256':digest(prepared), 'framing':framing,
               'prompts':prompts, 'negative_prompt':negative, 'sampling':profile,
               'workflow_sha256':digest(template), 'attention_mode':os.getenv('ATTENTION_MODE','sdpa'),
               'model_revision':os.getenv('WAN_MODEL_REVISION','UNPINNED')}
    revisions = Path(os.getenv('DATA_DIR','/workspace/elevation-data')) / 'installed-revisions.txt'
    request['installed_revisions_sha256'] = digest(revisions) if revisions.is_file() else None
    inventory = revisions.parent / 'models/wan_model_inventory.json'
    request['inventory_sha256'] = digest(inventory) if inventory.is_file() else None
    # Graph fingerprint includes effective graph logic (not remote model bytes).
    request['graph_sha256'] = hashlib.sha256(json.dumps(graph('INPUT','PREFIX',prompts['left'],negative,profile=profile),sort_keys=True).encode()).hexdigest()
    request_hash = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    run_root = root / 'video_arcs' / request_hash[:20]
    run_root.mkdir(parents=True, exist_ok=True)
    atomic_json(run_root / 'request.json', request)
    processing = root / 'state/video_processing.json'
    old = read_state(processing)
    loop = root / 'showcase_combined.mp4'
    if old.get('request_hash') == request_hash and verified_video(root,image):
        # Ensure branch aliases still match the publication receipt.
        if all((root/f'showcase_{d}.mp4').is_file() and digest(root/f'showcase_{d}.mp4') == old.get('sources',{}).get(d) for d in ('left','right')):
            atomic_copy(root/'showcase_left.mp4',root/'showcase_forward.mp4')
            return old
    # Old outputs must not be mistaken for the current request. Keep a local history.
    for name in ('showcase_combined.mp4','showcase.mp4','showcase_left.mp4','showcase_right.mp4','showcase_forward.mp4'):
        path=root/name
        if path.exists():
            archive=root/'previous_videos'/f'invalidated-{request_hash[:8]}-{time.time_ns()}'
            archive.mkdir(parents=True,exist_ok=True); path.replace(archive/name)
    for name in ('showcase.json','showcase_left.json','showcase_right.json'):
        (root/'state'/name).unlink(missing_ok=True)
    report = {'status':'RUNNING','request_hash':request_hash,'source_sha256':request['source_sha256'],
              'quality_revision':QA_REVISION,'processing_revision':REVISION,'framing':framing,'sampling':profile,
              'screening_scope':'Technical and motion heuristics only; geometry, SKU identity and physical camera pose unverified',
              'branches':{}}
    atomic_json(processing,report)
    sources={}
    try:
        for direction in ('left','right'):
            branch = run_root/direction
            branch.mkdir(parents=True,exist_ok=True)
            attempts = sorted(branch.glob('attempt_*'))
            previous = [(a,read_state(a/'quality.json')) for a in attempts]
            pending = [a for a,q in previous if not q.get('status')]
            rejected = [a for a,q in previous if q.get('status')=='FAILED']
            accepted = [(a,q) for a,q in previous if q.get('status')=='PASSED' and q.get('quality_revision')==QA_REVISION and (a/'showcase_forward.mp4').is_file() and q.get('sha256')==digest(a/'showcase_forward.mp4')]
            if direction=='right' and accepted:
                accepted=[(a,q) for a,q in accepted if opening_and_seam(sources['left'],a/'showcase_forward.mp4',prepared)['status']=='PASSED']
            if accepted:
                attempt,quality=accepted[-1]
                source=attempt/'showcase_forward.mp4'
            else:
                # No unbounded automatic retries. Explicit retry grants another two attempts.
                if len(rejected)>=2 and not retry_failed and not pending:
                    raise RuntimeError(f'{direction} arc failed screening; use Resume / retry for two more attempts')
                budget=2 if retry_failed else max(0,2-len(rejected))
                quality={}
                for _ in range(max(budget,1) if pending else budget):
                    if pending:
                        attempt=pending.pop(0)
                    else:
                        number=max([int(a.name.split('_')[-1]) for a in branch.glob('attempt_*')]+[0])+1
                        attempt=branch/f'attempt_{number:03d}'
                    number=int(attempt.name.split('_')[-1]); state_dir=attempt/'state';state_dir.mkdir(parents=True,exist_ok=True)
                    checkpoint=state_dir/'showcase_forward.json'; workflow_path=state_dir/'showcase_forward_workflow.json'
                    source=attempt/'showcase_forward.mp4'
                    saved=read_state(checkpoint)
                    if checkpoint.exists() and not saved:
                        raise RuntimeError(f'Corrupt inference receipt {checkpoint}; inspect queue before resubmission')
                    if not (saved.get('status')=='COMPLETED' and source.is_file() and saved.get('sha256')==digest(source)):
                        seed=profile['seed']+(0 if direction=='left' else 10000)+(number-1)*97
                        g=json.loads(workflow_path.read_bytes()) if workflow_path.is_file() else graph(backend.upload(prepared),f'studio/arc/{request_hash[:20]}/{direction}/{number}',prompts[direction],negative,seed,profile)
                        preflight(backend,g)
                        progress(f'Generating {direction} arc, attempt {number}: {profile["width"]}x{profile["height"]}, {profile["model_frames"]} frames')
                        def execute(workflow):
                            return backend.execute(workflow,source,checkpoint,video=True,retry_failed=retry_failed)
                        try: run_wan_job(backend,attempt,g,execute)
                        finally: backend.release_after_job()
                    try:
                        validate(probe(source),profile['model_frames'],profile['fps'],(profile['width'],profile['height']),delivery=False)
                        quality=assess_camera_motion(source,direction)
                        opening=opening_and_seam(sources.get('left',source),source,prepared)
                        quality['opening']=opening
                        if opening['status']!='PASSED':
                            quality['status']='FAILED';quality.setdefault('reasons',[]).extend(opening['reasons'])
                    except Exception as exc:
                        quality={'status':'FAILED','reasons':[str(exc)]}
                    quality.update(sha256=digest(source),attempt=number,quality_revision=QA_REVISION)
                    atomic_json(attempt/'quality.json',quality)
                    report['branches'][direction]=quality;atomic_json(processing,report)
                    if quality['status']=='PASSED': break
                    progress(f'{direction} screening rejected: {quality.get("reasons")}')
                if quality.get('status')!='PASSED':
                    raise RuntimeError(f'{direction} arc failed screening (up to two attempts); use Resume / retry')
            sources[direction]=source
            atomic_json(root/'state'/f'showcase_{direction}.json',{'status':'COMPLETED','sha256':digest(source),'request_hash':request_hash,'screened':True})
            report['branches'][direction]=quality;atomic_json(processing,report)
        seam=opening_and_seam(sources['left'],sources['right'],prepared)
        report['center_screen']=seam
        if seam['status']!='PASSED': raise RuntimeError('Center alignment screening failed: '+str(seam['reasons']))
        progress(f'Rendering screened arcs at {FPS} FPS')
        candidate=run_root/'candidate.mp4'
        info=render_arcs(sources['left'],sources['right'],candidate)
        final=final_screen(candidate,LEG_FRAMES);report['final_screen']=final
        if final['status']!='PASSED':
            # Keep candidates for diagnosis; next explicit retry may replace right branch.
            right_quality=sources['right'].parent/'quality.json'
            q=read_state(right_quality);q.update(status='FAILED',reasons=final['reasons']);atomic_json(right_quality,q)
            raise RuntimeError('Final loop screening failed: '+str(final['reasons']))
        for d,source in sources.items():
            atomic_copy(source,root/f'showcase_{d}.mp4')
            atomic_json(root/'state'/f'showcase_{d}.json',{'status':'COMPLETED','sha256':digest(source),'request_hash':request_hash})
        atomic_copy(sources['left'],root/'showcase_forward.mp4')
        atomic_copy(candidate,loop)
        report.update(info,status='COMPLETED',sources={d:digest(v) for d,v in sources.items()},sha256=digest(loop))
        atomic_json(processing,report)
        return report
    except Exception as exc:
        report.update(status='REVIEW_REQUIRED',error=str(exc));atomic_json(processing,report)
        loop.unlink(missing_ok=True)
        raise


