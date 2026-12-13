"""Direct generation: no vision review, localization, masks or semantic retry loop."""
import random
from . import workflows
from .storage import atomic_json

MODE = 'direct-materials-v19'


PRODUCT_COUNTS = {'wood': 2, 'acp': 2, 'marble': 1}


def choose_options(catalog, seed, *, allow_empty=False):
    """Choose each reference once per option, favoring fresh products in option 2."""
    rng = random.Random(f'facade-products:{seed}')
    options = {'1': {}, '2': {}}
    for family, limit in PRODUCT_COUNTS.items():
        pool = sorted(catalog.get(family, []), key=lambda product: product['id'])
        if len({p['id'] for p in pool}) != len(pool):
            raise ValueError(f'Duplicate {family} product IDs')
        rng.shuffle(pool)
        count = min(limit, len(pool))
        first = pool[:count]
        second = pool[count:count * 2]
        options['1'][family] = first
        options['2'][family] = second + rng.sample(first, count - len(second))
    if not allow_empty and not any(options['1'].values()):
        raise ValueError('No catalogue references are available for material application')
    return options


def bind_options(options, catalogue):
    """Bind sampled IDs to the project-local reference images in graph input order."""
    lookup = {(kind, row['id']): row for kind, rows in catalogue.items() for row in rows}
    saved = {}
    for option, groups in options.items():
        saved[option] = []
        for family in PRODUCT_COUNTS:
            for index, product in enumerate(groups[family]):
                role = 'marble accent' if family == 'marble' else ('primary', 'secondary')[index] + ' ' + family
                saved[option].append({**lookup[family, product['id']], 'family': family, 'role': role})
    return saved


def material_selection(p, option):
    from .v18 import seed_for
    key=str(option)
    saved=p.config.setdefault('direct_material_options',{})
    if key not in saved:
        rng=random.Random(seed_for(p.config,f'direct_materials_{option}',p.project))
        rows=[]
        for family in ('wood','marble','acp'):
            available=list(p.config['catalogue'].get(family,[]))
            rng.shuffle(available)
            rows.extend({**row,'family':family} for row in available[:PRODUCT_COUNTS[family]])
        if not rows:
            raise ValueError('No catalogue references are available for material application')
        saved[key]=rows
        atomic_json(p.project/'project.json',p.config)
    return saved[key]


def material_prompt(rows):
    placements = {
        'primary wood': 'clad a broad recessed wall or entrance bay from corner to corner',
        'secondary wood': 'finish a separate sheltered soffit or smaller recessed wall; keep its grain distinct',
        'primary acp': 'panel a prominent solid wall bay, including a currently white or pale bay where present',
        'secondary acp': 'finish a separate solid fascia or frame continuously along its visible length',
        'marble accent': 'clad one continuous solid feature, such as an entrance pier from plinth to soffit or a whole plinth run',
    }
    references = []
    seen = set()
    for i, row in enumerate(rows, 2):
        family = row['family']
        role = row.get('role')
        if not role:
            role = 'marble accent' if family == 'marble' else (
                ('secondary ' if family in seen else 'primary ') + family
            )
        seen.add(family)
        references.append(f'Image {i}: {role} — {placements[role]}.')
    return (
        'Redesign the entire front elevation of the building in Image 1 using the supplied material swatches '
        'and coordinating exterior paint. Image 1 fixes the architecture and viewpoint. Its old finish layout '
        'can change. Design the entrance, ground floor and upper facade as one composition. '
        'Bring at least one substantial currently white or plain opaque wall into the cladding design where '
        'present. Choose which wall bays to clad and which surrounding walls to keep painted. '
        + ' '.join(references) +
        ' If a suggested feature is absent, use another existing solid surface of similar scale. '
        'Give each selected surface one finish edge to edge, including visible corner returns. '
        'End cladding at a corner, reveal, slab edge or opening. Carry a finish around windows within the '
        'same bay; avoid isolated patches below windows and abrupt material changes halfway down a pier. '
        'Match each numbered swatch in color, grain or veining, pattern scale and sheen. Use straight ACP '
        'panel joints and aligned stone slabs. Keep transparent balcony glass and window panes clear, and '
        'keep open railings open. Preserve the exact footprint, floors, roofline, slabs, columns, balconies, '
        'door and window openings, camera angle, crop and perspective. '
        'Retain painted walls, geometry, openings, lighting and the original camera view. '
        'Return one photorealistic street view '
        'of the completed facade in the original lighting, without labels or text.'
    )


def prepare(p):
    from .v18 import seed_for, aliases, progress
    root,cfg=p.project,p.config
    cfg['blocked_designs']={}
    cfg['quality_warnings']=[]
    cfg['cleanup_requires_refresh']=False
    atomic_json(root/'project.json',cfg)
    if all(p.verified_option(i) for i in (1,2)):
        return
    old=p.backend.release_between_jobs
    p.backend.release_between_jobs=False
    try:
        if not p.reuse_cleanup():
            progress(p,'Cleanup · BF16 · 25 steps')
            image=p.backend.upload(root/'working.png')
            graph=workflows.v18_edit_graph(image,cfg['cleanup_prompt'],seed_for(cfg,'cleanup',root),
                *cfg['working_size'],f'studio/{root.name}/cleaned',cleanup=True,precision='bf16')
            p.execute(graph,'cleaned.png')
        aliases(p,'cleaned.png','cleaned_building.png')
        precision=cfg['sampling'].get('design_precision','bf16')
        if cfg.get('design_batch_size',1) == 2:
            prepare_pair(p)
        else:
            # Legacy saved FP32 projects preserve their recorded precision on Resume.
            if precision != 'bf16':p.backend.release()
            image=p.backend.upload(p.model_image('cleaned.png'))
            for option in (1,2):
                name=f'design_{option}'
                if not p.reuse_saved(name+'.png'):
                    progress(p,f'Design {option}/2 · {precision.upper()} · {cfg["sampling"]["design_steps"]} steps')
                    graph=workflows.v18_edit_graph(image,cfg['design_prompts'][str(option)],seed_for(cfg,name,root),
                        *cfg['working_size'],f'studio/{root.name}/{name}',precision=precision,steps=cfg['sampling']['design_steps'])
                    if cfg.get('design_prompt_revision') == 'complete-architecture-v20':
                        from .prompts_v18 import COMPLETE_DESIGN_NEGATIVE
                        graph['7']['inputs']['prompt']=COMPLETE_DESIGN_NEGATIVE
                    p.execute(graph,name+'.png')
                aliases(p,name+'.png',f'design_option_{option}.png')
        p.backend.release()
        for option in (1,2):
            if not p.verified_option(option):
                steps=cfg['sampling'].get('material_steps',45)
                progress(p,f'Materials {option}/2 · BF16 · one {steps}-step pass with all selected references')
                rows=material_selection(p,option)
                source=p.backend.upload(p.model_image(f'design_{option}.png'))
                references=[p.backend.upload(root/row['reference']) for row in rows]
                # Resume a submitted material pass with the prompt in its recorded workflow.
                saved_graph = p.saved_graph(f'option_{option}.png')
                prompt = saved_graph['7']['inputs']['prompt'] if saved_graph else material_prompt(rows)
                atomic_json(root/f'material_inputs_{option}.json',{'products':rows,'prompt':prompt,'steps':steps})
                graph=workflows.direct_material_graph(source,references,prompt,seed_for(cfg,f'option_{option}',root),
                                                      f'studio/{root.name}/option_{option}',steps=steps)
                p.execute(graph,f'option_{option}.png')
                cfg.setdefault('option_sources',{})[str(option)]=f'design_{option}'
            aliases(p,f'option_{option}.png',f'final_option_{option}.png')
        cfg['status']='AWAITING_SELECTION'
        atomic_json(root/'project.json',cfg)
    finally:
        p.backend.release_between_jobs=old
        p.backend.release_after_job()


def prepare_pair(p):
    from .v18 import seed_for, aliases, progress, retry_seed
    from .images import restore_framing
    from .storage import digest
    import json
    root,cfg=p.project,p.config
    state=p.state/'design_pair.json'
    graph_path=p.state/'design_pair_workflow.json'
    if graph_path.exists():
        graph=json.loads(graph_path.read_text())
    else:
        graph=workflows.paired_design_graph(p.backend.upload(p.model_image('cleaned.png')),
            cfg['design_batch_prompt'],seed_for(cfg,'design_pair',root),*cfg['working_size'],
            f'studio/{root.name}/design_pair',steps=cfg['sampling']['design_steps'])
    graph=retry_seed(p,'design_pair',graph,sampler='11')
    progress(p,f'Designs A + B together · BF16 · batch size 2 · {cfg["sampling"]["design_steps"]} steps')
    raw=[p.model_image(f'design_{i}.png') for i in (1,2)]
    p.backend.execute_pair(graph,raw,state,retry_failed=p.retry_failed)
    batch=json.loads(state.read_text())
    for i,path in enumerate(raw,1):
        output=root/f'design_{i}.png'
        restore_framing(path,output,cfg['geometry'])
        atomic_json(p.state/f'design_{i}.json',{'status':'COMPLETED','sha256':digest(path),
            'export_sha256':digest(output),'batch_source':'design_pair','batch_index':i-1,
            'prompt_id':batch['prompt_id'],'fingerprint':batch['fingerprint']})
        atomic_json(p.state/f'design_{i}_workflow.json',graph)
        aliases(p,f'design_{i}.png',f'design_option_{i}.png')
    cfg['design_batch']={'size':2,'seed':graph['11']['inputs']['seed'],'noise_indices':[0,1],
                         'shared_prompt':cfg['design_batch_prompt']}
    atomic_json(root/'project.json',cfg)
