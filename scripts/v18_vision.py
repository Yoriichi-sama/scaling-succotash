#!/usr/bin/env python3
"""Actual local GroundingDINO/SAM/Qwen3-VL inference, isolated from ComfyUI."""
import gc
import json
import os
import sys
import time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.storage import atomic_json


def parse_json(reply):
    reply = reply.strip()
    if reply.startswith('```'):
        reply = reply.split('\n',1)[1].rsplit('```',1)[0].strip()
    value = json.loads(reply)
    if not isinstance(value,dict):
        raise ValueError('Expected a JSON object')
    return value


class Vision:
    def __init__(self):
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
        self.torch = torch
        path = Path(os.getenv('QWEN_VL_MODEL_DIR', str(Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'models/qwen3-vl-8b-instruct')))
        # Do not displace the resident 2.1 model or overcommit another process's VRAM.
        from studio.gpu_handoff import require_gpu_memory
        free = require_gpu_memory(torch, 22*1024**3)
        self.device = 'cuda'
        started = time.monotonic()
        self.processor = AutoProcessor.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        self.model = Qwen3VLForConditionalGeneration.from_pretrained(path, dtype=torch.bfloat16,
            device_map={'':self.device}, attn_implementation='sdpa', local_files_only=True, trust_remote_code=False).eval()
        print(json.dumps({'model':'Qwen3-VL-8B-Instruct','load_seconds':time.monotonic()-started,'device':self.device,'vram_free_before':free}),flush=True)

    def ask(self, paths, prompt):
        from PIL import Image
        images = []
        for path in paths:
            with Image.open(path) as source:
                image = source.convert('RGB'); image.thumbnail((1280,1280)); images.append(image)
        last = None
        for attempt in range(2):
            instruction = prompt + ('\nReturn a valid JSON object only, with all required fields.' if attempt else '')
            content = [{'type':'image'} for _ in images] + [{'type':'text','text':instruction}]
            template = self.processor.apply_chat_template([{'role':'user','content':content}],tokenize=False,add_generation_prompt=True)
            inputs = self.processor(text=[template],images=images,return_tensors='pt',min_pixels=256*32*32,max_pixels=1280*1280).to(self.device)
            inputs.pop('token_type_ids',None)
            with self.torch.inference_mode():
                generated = self.model.generate(**inputs, max_new_tokens=2400,do_sample=False)
            reply = self.processor.batch_decode(generated[:,inputs.input_ids.shape[1]:],skip_special_tokens=True)[0]
            print('VL_REPLY',reply,flush=True)
            try: return parse_json(reply)
            except (ValueError,TypeError) as exc: last = exc
        raise ValueError('Qwen3-VL returned invalid JSON twice') from last


def segment(request):
    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoProcessor, AutoModelForZeroShotObjectDetection, SamModel, SamProcessor
    from studio.vision_runtime import overlay
    path = Path(request['image']); folder = Path(request['folder']); folder.mkdir(parents=True,exist_ok=True)
    with Image.open(path) as source: image = source.convert('RGB')
    base = Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'models'
    from studio.gpu_handoff import require_gpu_memory
    require_gpu_memory(torch, 4*1024**3)
    device = 'cuda'
    processor = AutoProcessor.from_pretrained(base/'grounding-dino-tiny',local_files_only=True)
    detector = AutoModelForZeroShotObjectDetection.from_pretrained(base/'grounding-dino-tiny',local_files_only=True).to(device).eval()
    sam_processor = SamProcessor.from_pretrained(base/'sam-vit-base',local_files_only=True)
    sam = SamModel.from_pretrained(base/'sam-vit-base',local_files_only=True).to(device).eval()
    queries = {'wood':'wooden facade cladding panel.', 'marble':'marble stone facade cladding panel.',
               'acp':'aluminum composite facade panel.', 'paint':'painted plaster wall.',
               'glass':'glass window.', 'door':'door doorway.', 'railing':'balcony railing.',
               'metal':'metal railing.', 'sky':'sky.', 'ground':'ground pavement.',
               'opening':'open doorway unfinished window opening.', 'roof_boundary':'roof edge.',
               'balcony_edge':'balcony edge.', 'concrete':'concrete wall surface.'}
    records=[]
    # Cache the SAM image embedding across all box prompts for this design.
    sam_image = sam_processor(images=image, return_tensors='pt').to(device)
    with torch.inference_mode(): embeddings = sam.get_image_embeddings(sam_image['pixel_values'])
    for kind, query in queries.items():
        inputs = processor(images=image,text=query,return_tensors='pt').to(device)
        with torch.inference_mode(): outputs = detector(**inputs)
        detected = processor.post_process_grounded_object_detection(outputs,inputs.input_ids,
            threshold=.45 if kind in ('wood','marble','acp') else .30,text_threshold=.25,target_sizes=[(image.height,image.width)])[0]
        order = detected['scores'].argsort(descending=True).tolist()[:12]
        for index in order:
            box = detected['boxes'][index].tolist()
            x0,y0,x1,y1 = [int(round(v)) for v in box]
            x0,y0,x1,y1 = max(0,x0),max(0,y0),min(image.width,x1),min(image.height,y1)
            if x1<=x0 or y1<=y0: continue
            sam_inputs = sam_processor(images=image,input_boxes=[[[x0,y0,x1,y1]]],return_tensors='pt').to(device)
            sam_inputs.pop('pixel_values')
            with torch.inference_mode():
                result = sam(image_embeddings=embeddings,input_boxes=sam_inputs['input_boxes'],multimask_output=True)
            scores = result.iou_scores[0,0]
            best = int(scores.argmax())
            masks = sam_processor.image_processor.post_process_masks(result.pred_masks.cpu(),sam_inputs['original_sizes'].cpu(),sam_inputs['reshaped_input_sizes'].cpu())[0]
            mask = masks[0,best].numpy().astype(bool)
            # A SAM mask wandering far beyond its detector box is not a reliable target.
            within = np.zeros_like(mask);within[y0:y1,x0:x1]=True
            if not mask.any() or (mask & ~within).sum()/mask.sum() > .10: continue
            mask &= within
            confidence = float(scores[best])
            if confidence < (.88 if kind in ('wood','marble','acp') else .80): continue
            name = f'{kind}_{len(records):03d}.png'
            target = folder/name
            Image.fromarray(mask.astype('uint8')*255).save(target)
            records.append({'kind':kind,'score':float(detected['scores'][index]),'sam_score':confidence,
                            'mask_path':str(target),'box':[x0,y0,x1,y1]})
    del detector,sam,embeddings,processor,sam_processor
    gc.collect()
    if torch.cuda.is_available(): torch.cuda.empty_cache()
    candidates=[r for r in records if r['kind'] in ('wood','marble','acp')]
    if candidates:
        vision=Vision()
        for row in candidates:
            diagnostic=Path(row['mask_path']).with_name(Path(row['mask_path']).stem+'_overlay.png')
            overlay(path,row['mask_path'],diagnostic)
            prompt = ('Image 1 is the building design. Image 2 highlights a proposed editing mask in red. '
                      f'Is this mask confined to EXISTING {row["kind"]} facade cladding surfaces? '
                      'Reject masks including paint, plaster, glass, doors, openings, sky, ground or unrelated structure. '
                      'Do not treat red overlay color as a material. If ambiguous, do not approve. '
                      'Return JSON only: {"material_correct":true/false/null,"boundary_correct":true/false/null,"confidence":"high"/"medium"/"low","issues":[strings]}.')
            review=vision.ask([str(path),str(diagnostic)],prompt)
            row['semantic_review']=review
            row['semantic_verified']=review.get('material_correct') is True and review.get('boundary_correct') is True and review.get('confidence') in ('high','medium')
    return {'candidates':records,'size':list(image.size),'models':{'detector':'IDEA-Research/grounding-dino-tiny','segmentation':'facebook/sam-vit-base','semantic':'Qwen/Qwen3-VL-8B-Instruct'}}


def main():
    if sys.platform == 'linux' and os.getenv('STUDIO_REPORT_PARENT_PID'):
        import ctypes, signal
        if ctypes.CDLL(None,use_errno=True).prctl(1,signal.SIGTERM,0,0,0) != 0:
            raise RuntimeError('Could not attach analysis worker to parent')
        if os.getppid()!=int(os.environ['STUDIO_REPORT_PARENT_PID']):
            raise SystemExit('Parent already stopped')
    import torch
    if torch.cuda.is_available(): torch.cuda.reset_peak_memory_stats()
    operation,source,target=sys.argv[1:]
    request=json.loads(Path(source).read_text())
    if operation == 'segment': result=segment(request)
    elif operation == 'assess': result={'assessment':Vision().ask(request['images'],request['prompt'])}
    elif operation == 'assess_batch':
        vision=Vision()
        result={'assessments':[vision.ask(check['images'],check['prompt']) for check in request['checks']]}
    else: raise ValueError('Unknown analysis operation')
    result['gpu_peak'] = {'allocated_bytes':torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None, 'reserved_bytes':torch.cuda.max_memory_reserved() if torch.cuda.is_available() else None}
    atomic_json(target,result)

if __name__=='__main__': main()
