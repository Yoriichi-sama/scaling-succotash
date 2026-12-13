"""V18 client exports; no masks, diagnostic overlays, private logs or filesystem paths."""
import hashlib
import json
import zipfile
from pathlib import Path
from .storage import digest, atomic_json
from .quality import generation_details


def package_v18(project, video=False):
    if video:
        raise ValueError("Image-only export")
    root=Path(project);cfg=json.loads((root/'project.json').read_text())
    names=['original.png','cleaned_building.png','design_option_1.png','design_option_2.png',
           'final_option_1.png','final_option_2.png']
    for stem, alias in [('cleaned','cleaned_building.png'),('design_1','design_option_1.png'),('design_2','design_option_2.png')]:
        state=json.loads((root/'state'/f'{stem}.json').read_text())
        expected=state.get('export_sha256') or state.get('sha256')
        if state.get('status')!='COMPLETED' or digest(root/alias)!=expected:
            raise RuntimeError('Saved base image has changed; restore it before exporting')
    for i in (1,2):
        state=json.loads((root/'state'/f'option_{i}.json').read_text())
        if state.get('status')!='COMPLETED' or digest(root/f'final_option_{i}.png')!=state.get('export_sha256'):
            raise RuntimeError('Final image has changed; refusing to export an unverified file')
    products=[]
    seen_refs=set()
    for kind, rows in ({} if cfg.get('generation_mode') == 'v22-complete-elevation' else cfg['catalogue']).items():
        for row in rows:
            path=root/row['reference']
            if digest(path)!=row['reference_sha256']: raise RuntimeError('Saved product reference changed')
            if row['reference'] not in seen_refs:
                names.append(row['reference']);seen_refs.add(row['reference'])
                products.append({'kind':kind,'id':row['id'],'name':row['name'],'reference':row['reference']})
    expected_refs = {}
    for opt_rows in cfg.get('direct_material_options', {}).values():
        for row in opt_rows:
            ref = row.get('reference')
            if cfg.get("generation_mode") == "v22-complete-elevation":
                if (not ref or not (root/ref).is_file() or (root/ref).is_symlink()
                        or digest(root/ref) != row.get("reference_sha256")):
                    raise RuntimeError("Saved material reference changed. Regenerate before exporting.")
                expected_refs[ref] = row["reference_sha256"]
            if ref and ref not in seen_refs and (root / ref).is_file():
                names.append(ref);seen_refs.add(ref)
                products.append({'kind':row['family'],'id':row['id'],'name':row['name'],'reference':ref})
    if video and cfg.get('video_pipeline') == 'wan22-pod-arc-v2':
        names += ['selected_final.png', 'showcase_left.mp4', 'showcase_right.mp4', 'showcase_forward.mp4', 'showcase_combined.mp4', 'project_summary.txt']
    elif video and cfg.get('video_pipeline') in ('wan22-pod-curve-v1', 'wan22-serverless-curve-v1'):
        names += ['selected_final.png', 'showcase_forward.mp4', 'showcase_combined.mp4', 'project_summary.txt']
    elif video and cfg.get('video_pipeline') == 'wan22-native-v1':
        names += ['selected_final.png','forward.mp4','project_summary.txt']
        if cfg.get('video_reverse',False):names += ['reverse.mp4','final_loop.mp4']
    elif video:
        names += (['selected_final.png','forward.mp4','reverse.mp4','final_loop.mp4','project_summary.txt'] if cfg.get('video_pipeline') == 'wan22-lightning-v1' else ['selected_final.png','showcase_forward.mp4','showcase_reverse.mp4','showcase_combined.mp4','project_summary.txt'])
    if any(not(root/name).is_file() or (root/name).is_symlink() for name in names):
        raise RuntimeError('Cannot export until all requested outputs are complete')
    options={}
    if cfg.get('generation_mode') == 'v22-complete-elevation':
        from .material_review import sync_review, archive_identity
        from .reference_integrity import verify_selection
        for opt in (1,2):
            verify_selection(root, cfg, opt)
        reviews = sync_review(root, cfg)
        if not all(r["available"] for r in reviews.values()):
            raise RuntimeError("Candidate differs from the saved material reference or output")
        identity = archive_identity(root, cfg)
        options={str(i):{'renderer': 'projection' if str(i) in cfg.get('surface_maps',{}) else 'native_or_noop',
                 'sku_verified':False, **reviews[str(i)],
                 'requested_products':[{'family':row['family'],'product_id':row['id'],'name':row['name']}
                 for row in cfg.get('direct_material_options',{}).get(str(i),[])]} for i in (1,2)}
    elif cfg.get('generation_mode') == 'direct-materials-v19':
        options={str(i):{'review':'disabled', 'requested_products':[{'family':row['family'],'product_id':row['id']}
                 for row in cfg.get('direct_material_options',{}).get(str(i),[])]} for i in (1,2)}
    else:
        for i in (1,2):
            report=root/f'quality_option_{i}.json'
            value=json.loads(report.read_text()) if report.exists() else {'warnings':['Quality review unavailable'],'passes':[]}
            options[str(i)]={'warnings':value['warnings'],'applied_products':[{'role':v['role'],'product_id':v['product_id']} for v in value.get('passes', []) if v.get('product_id')],
                             'skipped_roles':[v['role'] for v in value.get('passes', []) if v.get('status')=='skipped_after_qc_failure']}
    info={'version':cfg.get('version',18),'building_type':cfg['building_type'],'subtype':cfg['subtype'],'theme':cfg['theme'],
          'palette':cfg['palette'],'finish':cfg['finish'],'selected':cfg.get('selected'),'products':products,
          'options':options,'warnings':cfg.get('quality_warnings',[]),
          'notice':'AI visualizations. Selected product references are not proof of exact visual application. Raw output and warnings are retained; inspect the image.'}
    if cfg.get('generation_mode') == 'direct-materials-v19':
        info['notice']='AI visualizations. All selected products were supplied together to one generation pass per design. No automated visual review or product-match verification was performed.'
    archive=root/('deliverables.zip' if video else 'images.zip'); temporary=archive.with_suffix('.zip.part')
    with zipfile.ZipFile(temporary,'w',zipfile.ZIP_DEFLATED) as output:
        for name in dict.fromkeys(names):
            if name in expected_refs:
                data = (root/name).read_bytes()
                if hashlib.sha256(data).hexdigest() != expected_refs[name]:
                    raise RuntimeError("Saved material reference changed during export")
                output.writestr(root.name+'/'+name, data)
            elif name in ('materials_1.html','materials_2.html'):
                # Live reports use legacy option names; client archives use final_option names.
                html=(root/name).read_text()
                for i in (1,2): html=html.replace(f'src="option_{i}.png"',f'src="final_option_{i}.png"')
                output.writestr(root.name+'/'+name,html)
            else:
                output.write(root/name,root.name+'/'+name)
        output.writestr(root.name+'/project_information.json',json.dumps(info,indent=2))
        details = generation_details(root)
        if cfg.get("generation_mode") == "v22-complete-elevation":
            details.update(quality_warnings=cfg["quality_warnings"], material_reviews=reviews)
        output.writestr(root.name+'/generation_details.json',json.dumps(details,indent=2))
    with zipfile.ZipFile(temporary) as output:
        if output.testzip(): raise RuntimeError('ZIP validation failed')
    if cfg.get("generation_mode") == "v22-complete-elevation":
        if identity != archive_identity(root, cfg):
            raise RuntimeError("Candidate changed during export")
        atomic_json(root/"state"/"images_export.json", {"identity":identity,"sha256":digest(temporary)})
    temporary.replace(archive)
    return archive
