"""V18 orchestration layered over the existing project, transport and gallery APIs."""
import json
import os
import shutil
import time
from pathlib import Path
from PIL import Image
from . import workflows, prompts
from . import prompts_v18 as briefs
from .settings import resolve_seed
from .storage import ROOT, atomic_json, digest, reference_names
from .materials import assign_regions
from .localization import save_roles, crop_context, composite
from .vision_runtime import assess, assess_many, invoke, read, overlay, passed, GEOMETRY_CHECK, DESIGN_CHECK, PRODUCT_CHECK, DIVERSITY_CHECK


def seed_for(cfg, key, root):
    seeds=cfg.setdefault('stage_seeds',{})
    if key not in seeds:
        used=set(seeds.values())
        if cfg.get('generation_mode') == 'v22-complete-elevation':
            import hashlib
            from .settings import SEED_LIMIT
            token = f"v22:{cfg['seed']}:{key}".encode('ascii')
            value = int.from_bytes(hashlib.sha256(token).digest()[:8], 'big') % SEED_LIMIT
            while value in used:
                value = (value + 1) % SEED_LIMIT
        else:
            value=resolve_seed(-1)
            while value in used: value=resolve_seed(-1)
        seeds[key]=value
        atomic_json(root/'project.json',cfg)
    return seeds[key]


def configure(root, cfg):
    if os.getenv("STUDIO_GENERATION_MODE", "v22") == "v22":
        from .v22 import configure_v22
        return configure_v22(root, cfg)
    precision=os.getenv('QWEN2511_PRECISION','bf16').lower()
    if precision not in ('fp32','bf16'): raise ValueError('Use QWEN2511_PRECISION=fp32 or bf16; BF32 is not a format')
    design_steps=int(os.getenv('QWEN2511_DESIGN_STEPS','70' if os.getenv('STUDIO_GENERATION_MODE','direct') == 'direct' else '40'))
    if not 20 <= design_steps <= 100: raise ValueError('QWEN2511_DESIGN_STEPS must be between 20 and 100')
    cfg.update(version=18, business_name='', sampling={'cleanup_steps':25,'design_steps':design_steps,'material_steps':50,
        'qwen2511_precision':precision,'qwen21_precision':'bf16','material_cfg':1,'material_cache':'off'},
        material_policy='existing-regions-only-no-quota',quality_checks='masked-semantic-v18',
        facade_balance='Architect-selected finishes; catalogue products replace confidently localized existing regions only.',
        product_selection={'mode':'automatic','strategy':'detected-primary-secondary-v18'},
        model_manifest=json.loads((ROOT/'models.json').read_text()),
        model_ids={'cleanup_design':'Qwen/Qwen-Image-Edit-2511','product_replacement':'Qwen/Qwen-Image-2.1'},
        video_sampling={'steps':60,'fps':16,'model_frames':113,'output_frames':112})
    if os.getenv('STUDIO_GENERATION_MODE','direct') == 'direct':
        from .direct_materials import MODE
        cfg.update(version=21,design_prompt_revision='complete-architecture-v20',generation_mode=MODE, quality_checks='disabled',
                   product_selection={'mode':cfg['product_selection']['mode'],'strategy':'two-wood-two-acp-one-marble'},
                   material_policy='single-pass-multiple-products-no-quota',
                   execution_policy='independent-sequential', automatic_material_reports=False, material_estimator=False)
        # New rounds always use separate jobs, including installations with an old batch=2 .env.
        cfg['design_batch_size']=1
        cfg['sampling'].update(cleanup_precision='bf16', design_precision='bf16',
                               qwen2511_precision='bf16', material_steps=45)
    cfg.pop('design_prompt',None);cfg.pop('material_prompts',None)
    cfg['design_prompts']={str(i):briefs.design_prompt(cfg,i) for i in (1,2)}
    if cfg.get('design_batch_size') == 2:
        cfg['design_batch_prompt']=briefs.complete_design_prompt(cfg)
        cfg['design_prompts']={str(i):cfg['design_batch_prompt'] for i in (1,2)}
    cfg['catalogue']={}
    for kind in ('wood','marble','acp'):
        cfg['catalogue'][kind] = [
            {**product, 'reference': name, 'reference_sha256': digest(root / name)}
            for product, name in zip(cfg[kind], reference_names(cfg, kind))
        ]
    if cfg.get('generation_mode') == 'direct-materials-v19':
        from .direct_materials import bind_options
        cfg['direct_material_options'] = bind_options(cfg['material_options'], cfg['catalogue'])
    # Record exact available installation revisions without exposing credentials.
    inventory=Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'models/studio_model_inventory.json'
    cfg['checkpoint_identity']=json.loads(inventory.read_text()) if inventory.is_file() else {'status':'Run setup.sh to record installed checkpoint checksums'}
    revisions=Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'installed-revisions.txt'
    if revisions.is_file():
        (root/'state').mkdir(exist_ok=True)
        shutil.copy2(revisions,root/'state/installed-revisions.txt')
    atomic_json(root/'project.json',cfg)
    for key in ('cleanup','design_1','design_2','assignment_1','assignment_2'):
        seed_for(cfg,key,root)
    atomic_json(root/'resolved_design_prompts.json',cfg['design_prompts'])


def progress(p, message):
    print(message,flush=True)
    if hasattr(p,'progress'): p.progress(message)


def record(p, name, path, **extra):
    """Merge export/quality/business metadata into stage state without overwriting ComfyUI execution state."""
    state_path = p.state / (name + '.json')
    existing = {}
    if state_path.is_file():
        try:
            loaded = json.loads(state_path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, ValueError):
            existing = {}

    export_checksum = digest(path)
    raw_checksum = existing.get('sha256') or export_checksum

    merged = dict(existing)
    merged.update(extra)
    merged['status'] = existing.get('status') or 'COMPLETED'
    merged['sha256'] = raw_checksum
    merged['export_sha256'] = export_checksum

    # Structured separation of execution, artifacts, quality, and business state.
    exec_state = dict(existing.get('execution') or {})
    exec_state.setdefault('status', merged['status'])
    if 'prompt_id' in existing:
        exec_state['prompt_id'] = existing['prompt_id']
    if 'fingerprint' in existing:
        exec_state['fingerprint'] = existing['fingerprint']
    if 'seed' in extra:
        exec_state['seed'] = extra['seed']
    merged['execution'] = exec_state

    artifacts_state = dict(existing.get('artifacts') or {})
    artifacts_state['raw_sha256'] = raw_checksum
    artifacts_state['export_sha256'] = export_checksum
    merged['artifacts'] = artifacts_state

    quality_state = dict(existing.get('quality') or {})
    if 'review_status' in extra:
        quality_state['status'] = extra['review_status']
    if 'material_change' in extra and isinstance(extra['material_change'], dict):
        quality_state['material_change'] = extra['material_change']
    if quality_state:
        merged['quality'] = quality_state

    business_state = dict(existing.get('business') or {})
    if 'material_revision' in extra:
        business_state['material_revision'] = extra['material_revision']
    if 'applied_skus' in extra:
        business_state['applied_skus'] = extra['applied_skus']
    if business_state:
        merged['business'] = business_state

    atomic_json(state_path, merged)


def aliases(p, name, alias):
    source=p.project/name
    target=p.project/alias
    if not target.exists() or digest(target)!=digest(source): shutil.copy2(source,target)


def prepare(p):
    cfg,root=p.config,p.project
    if cfg.get('generation_mode') == 'v22-complete-elevation':
        from .v22 import prepare_v22
        return prepare_v22(p)
    if cfg.get('generation_mode') == 'direct-materials-v19':
        from .direct_materials import prepare as direct_prepare
        return direct_prepare(p)
    # Saved finals are immutable; do not re-run localization or QC merely to make a video.
    if all(p.verified_option(i) for i in (1,2)):
        for i in (1,2): aliases(p,f'option_{i}.png',f'final_option_{i}.png')
        return
    progress(p,'Cleaning and completing two building designs')
    old_policy=getattr(p.backend,'release_between_jobs',True)
    p.backend.release_between_jobs=False
    try:
        if not p.reuse_cleanup():
            image=p.backend.upload(root/'working.png')
            p.execute(workflows.v18_edit_graph(image,cfg['cleanup_prompt'],seed_for(cfg,'cleanup',root),*cfg['working_size'],
                'studio/'+root.name+'/cleaned',cleanup=True,precision=cfg['sampling']['qwen2511_precision']),'cleaned.png')
        aliases(p,'cleaned.png','cleaned_building.png')
        image=p.backend.upload(p.model_image('cleaned.png'))
        for i in (1,2):
            if not p.reuse_saved(f'design_{i}.png'):
                p.execute(workflows.v18_edit_graph(image,cfg['design_prompts'][str(i)],seed_for(cfg,f'design_{i}',root),*cfg['working_size'],
                    f'studio/{root.name}/design_{i}',precision=cfg['sampling']['qwen2511_precision'], steps=cfg['sampling']['design_steps']),f'design_{i}.png')
            aliases(p,f'design_{i}.png',f'design_option_{i}.png')
        p.backend.release()
        distinct = check_distinct_designs(p)
        progress(p,'Checking structure and complete finishing')
        reviews=assess_many(root, [('cleanup',[root/'original.png',root/'cleaned.png'],GEOMETRY_CHECK)] +
            [(f'design_{i}',[root/'cleaned.png',root/f'design_{i}.png'],DESIGN_CHECK) for i in (1,2)])
        cleanup=reviews['cleanup']
        # Cleanup may legitimately remove peripheral buildings; uncertain checks remain visible flags.
        cfg['cleanup_requires_refresh'] = cleanup.get('geometry_preserved') is False and cleanup.get('confidence') in ('high','medium')
        cfg['quality_warnings']=[]
        if distinct is not True:
            cfg['quality_warnings'].append('The two design compositions could not be confirmed as distinct after review.')
        if not passed(cleanup,['geometry_preserved']): cfg['quality_warnings'].append('Cleanup geometry could not be confirmed automatically.')
        for i in (1,2):
            result=reviews[f'design_{i}']
            if cfg['cleanup_requires_refresh'] or not passed(result,['geometry_preserved','fully_finished','photorealistic']):
                cfg['quality_warnings'].append(f'Design {i}: automated review flagged geometry, finishing or realism. Inspect the saved base design before use.')
                # No product edits are allowed on an uncertain base; keep it available for review/refresh.
                cfg.setdefault('blocked_designs',{})[str(i)]=result
            else: cfg.setdefault('blocked_designs',{}).pop(str(i),None)
        atomic_json(root/'project.json',cfg)
        for i in (1,2):
            if p.verified_option(i): continue
            if str(i) not in cfg.get('blocked_designs',{}):
                progress(p,f'Locating existing materials in design {i}')
                localization(p,i)
        for i in (1,2):
            if not p.verified_option(i): replacements(p,i)
        cfg['status']='AWAITING_SELECTION'
        atomic_json(root/'project.json',cfg)
    finally:
        p.backend.release_between_jobs=old_policy
        p.backend.release()


def localization(p, option):
    root,cfg=p.project,p.config
    source=root/f'design_{option}.png'
    cache=p.state/f'localization_{option}.json'
    source_hash=digest(source)
    if cache.exists():
        saved=read(cache)
        if saved.get('source_sha256')==source_hash:
            for region in saved['roles']:
                if digest(root/region['path'])!=region['sha256']: raise RuntimeError('Saved region mask changed; restore the project masks')
            return saved
    result=invoke(root,'segment',{'image':str(source.resolve()),'folder':str((root/'segmentation'/str(option)).resolve())})
    candidates=[]
    for row in result['candidates']:
        with Image.open(row['mask_path']) as mask: candidates.append({**row,'mask':mask.convert('L').copy()})
    with Image.open(source) as image: metadata=save_roles(root,option,candidates,image.size)
    assigned,skipped=assign_regions(cfg['catalogue'],metadata['roles'],seed_for(cfg,f'assignment_{option}',root),cfg,reference_root=root)
    for assignment in assigned:
        path=root/assignment['product']['reference']
        if digest(path)!=assignment['product']['reference_sha256']: raise RuntimeError('Product reference changed')
    saved={**metadata,'status':'COMPLETED','source_sha256':source_hash,'assignments':assigned,'skipped':skipped,'models':result['models']}
    atomic_json(cache,saved)
    atomic_json(root/f'product_assignments_{option}.json',saved)
    return saved


def replacements(p, option):
    root,cfg=p.project,p.config
    previous=root/f'design_{option}.png'
    warnings=[]; outcomes=[]
    if str(option) in cfg.get('blocked_designs',{}):
        warnings.append('Base design needs review; no product replacement was attempted. Generate 2 new designs to try another pair.')
        assignments=[]
    else:
        located=read(p.state/f'localization_{option}.json')
        assignments=located['assignments']
        warnings.extend(located['notes'])
        warnings.extend(item['reason']+' ('+item['role']+')' for item in located['skipped'])
    for assignment in assignments:
        role=assignment['role']; slug=f'product_{option}_{role.lower()}'
        folder=root/'passes'/slug;folder.mkdir(parents=True,exist_ok=True)
        checkpoint=folder/'approved.json'
        if checkpoint.exists():
            saved=read(checkpoint)
            if saved['source_sha256']!=digest(previous) or digest(folder/'approved.png')!=saved['output_sha256']:
                raise RuntimeError('Approved product checkpoint changed; restore this project before resuming')
            previous=folder/'approved.png';outcomes.append(saved);continue
        progress(p,f'Design {option} · {role.replace("_"," ").lower()} · 50 steps')
        source_hash=digest(previous)
        mask=root/assignment['path'];product=root/assignment['product']['reference']
        if digest(mask)!=assignment['sha256'] or digest(product)!=assignment['product']['reference_sha256']:
            raise RuntimeError('Saved mask or product changed')
        shutil.copy2(previous,folder/'previous.png')
        context=crop_context(previous,mask,folder/'input.png')
        atomic_json(folder/'context.json',context)
        prompt=briefs.product_prompt(role)
        # Exactly two bounded attempts; every actual attempt has its own recorded random seed.
        approved=False
        for attempt in (1,2):
            key=f'{slug}_attempt_{attempt}'
            output=folder/f'generated_{attempt}.png';composited=folder/f'composite_{attempt}.png'
            graph_file=p.state/(key+'_workflow.json')
            if graph_file.exists(): graph=read(graph_file)
            else:
                graph=workflows.v18_product_graph(p.backend.upload(folder/'input.png'),p.backend.upload(product),prompt,
                    seed_for(cfg,key,root),f'studio/{root.name}/{key}')
            graph = retry_seed(p, key, graph, sampler='9')
            p.backend.execute(graph,output,p.state/(key+'.json'),retry_failed=p.retry_failed)
            metrics=composite(previous,output,mask,context,composited)
            overlay(previous,mask,folder/'target_overlay.png')
            if metrics['changed_target_pixels']==0:
                review={'confidence':'high','issues':['No target pixels changed'],'product_matches':False}
            else:
                review=assess(root,key,[previous,composited,product,folder/'target_overlay.png'],PRODUCT_CHECK)
            result={'role':role,'product_id':assignment['product']['id'],'attempt':attempt,'seed':cfg['stage_seeds'][key],
                    'qc':review,'metrics':metrics,'source_sha256':source_hash,'output_sha256':digest(composited)}
            atomic_json(folder/f'review_{attempt}.json',result)
            if passed(review,['geometry_preserved','product_matches','region_correct','realistic_installation']):
                shutil.copy2(composited,folder/'approved.png')
                atomic_json(checkpoint,result)
                previous=folder/'approved.png';outcomes.append(result);approved=True;break
        if not approved:
            warnings.append(f'{role}: product edit failed review twice; previous approved image kept.')
            outcomes.append({'role':role,'status':'skipped_after_qc_failure'})
    target=root/f'option_{option}.png'
    shutil.copy2(previous,target)
    # Final model image is not consumed by another image pass; public framing is already restored.
    record(p,f'option_{option}',target,material_change={'warning':' '.join(warnings)},product_passes=outcomes)
    aliases(p,f'option_{option}.png',f'final_option_{option}.png')
    atomic_json(root/f'quality_option_{option}.json',{'warnings':warnings,'passes':outcomes,'automatic_review_only':True})
    cfg.setdefault('option_sources',{})[str(option)]=f'design_{option}'
    cfg.setdefault('quality_warnings',[]).extend(warnings)
    atomic_json(root/'project.json',cfg)


def make_video(p, option):
    raise RuntimeError("Video generation is disabled in the image-only release")


def retry_seed(p, key, graph, sampler):
    """Only explicit failed-inference retries change seed; transfer recovery does not."""
    state=p.state/(key+'.json')
    if not p.retry_failed or not state.exists() or read(state).get('status')!='FAILED':
        return graph
    folder=p.project/'attempt_history'/key
    folder.mkdir(parents=True,exist_ok=True)
    number=len(list(folder.glob('*.json')))//2+1
    for path in (state,p.state/(key+'_workflow.json')):
        if path.exists():shutil.move(str(path),str(folder/(str(number)+'-'+path.name)))
    seed_key=key+f'_inference_retry_{number}'
    seed_field = 'noise_seed' if graph[sampler]['class_type'] == 'SamplerCustom' else 'seed'
    actual_seed = seed_for(p.config,seed_key,p.project)
    graph[sampler]['inputs'][seed_field] = actual_seed
    if 'studio_stage_input' in graph:
        graph['studio_stage_input']['inputs']['seed'] = actual_seed
    p.config['stage_seeds'][key] = actual_seed
    if sampler == '220':
        graph['540']['inputs']['seed'] = graph[sampler]['inputs']['seed']
    atomic_json(p.project/'project.json',p.config)
    return graph


def check_distinct_designs(p):
    """One bounded retry of option 2 only, with its old image/workflow retained."""
    cfg,root=p.config,p.project
    # Never replace the source of any already approved product pass on resume.
    if (root/'passes').exists() and any((root/'passes').glob('*/approved.json')):
        return cfg.get('designs_distinct')
    paths=[root/'design_1.png',root/'design_2.png']
    def inspect():
        result=assess(root,'design_diversity',paths,DIVERSITY_CHECK)
        with Image.open(paths[0]) as a, Image.open(paths[1]) as b:
            from PIL import ImageChops, ImageStat
            if a.size==b.size:
                difference=ImageChops.difference(a.convert('RGB'),b.convert('RGB'))
                # Exact or essentially identical pixels are direct evidence, not semantic proof.
                nearly_identical=sum(ImageStat.Stat(difference).mean)/3 < .5
            else: nearly_identical=False
        duplicate=nearly_identical or (result.get('near_duplicates') is True and result.get('confidence') in ('high','medium'))
        return result,duplicate
    result,duplicate=inspect()
    if duplicate and not cfg.get('duplicate_retry_started'):
        progress(p,'Designs are too similar · regenerating only design 2')
        folder=root/'attempt_history/design_2_initial';folder.mkdir(parents=True,exist_ok=True)
        # Copy before committing the retry marker; a crash never destroys the previous design.
        for relative in ('design_2.png','model/design_2.png','state/design_2.json','state/design_2_workflow.json'):
            source=root/relative
            if source.exists():
                target=folder/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
        cfg['duplicate_retry_started']=True
        atomic_json(root/'project.json',cfg)
    if cfg.get('duplicate_retry_started') and not cfg.get('duplicate_retry_complete'):
        # Remove only the initial active checkpoint when it still has the archived fingerprint.
        archive=root/'attempt_history/design_2_initial/state/design_2.json'
        active=p.state/'design_2.json'
        if active.exists() and archive.exists() and read(active).get('fingerprint')==read(archive).get('fingerprint'):
            active.unlink();(p.state/'design_2_workflow.json').unlink(missing_ok=True)
        if not p.reuse_saved('design_2.png'):
            image=p.backend.upload(p.model_image('cleaned.png'))
            graph=workflows.v18_edit_graph(image,cfg['design_prompts']['2'],seed_for(cfg,'design_2_diversity_retry',root),*cfg['working_size'],
                f'studio/{root.name}/design_2_retry',precision=cfg['sampling']['qwen2511_precision'],steps=cfg['sampling']['design_steps'])
            p.execute(graph,'design_2.png')
        aliases(p,'design_2.png','design_option_2.png')
        p.backend.release()
        cfg['duplicate_retry_complete']=True;atomic_json(root/'project.json',cfg)
        result,duplicate=inspect()
    cfg['designs_distinct']=False if duplicate else True if result.get('near_duplicates') is False and result.get('confidence') in ('high','medium') else None
    atomic_json(root/'project.json',cfg)
    return cfg['designs_distinct']
