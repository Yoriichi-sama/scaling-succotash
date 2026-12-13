#!/usr/bin/env python3
"""One isolated Qwen3-VL session; exited after both design observations are saved."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.estimates import (ANALYSIS_PROMPT, MODEL_ID, analysis_fingerprint,
                              parse_finish, read, validate_finish)
from studio.storage import atomic_json
from studio.scale import SCALE_PROMPT, scale_fingerprint, parse_scale, validate_scale
from studio.report_runtime import ReportError, error_code, validated_reply


def pending_tasks(project):
    """Run 7 ft door scale and material coverage directly on each final design image (option_1 / option_2)."""
    project = Path(project)
    candidates = []
    for option in (1, 2):
        option_image = project / f"option_{option}.png"
        candidates.append((
            f"scale_{option}_analysis.json",
            [option_image],
            SCALE_PROMPT,
            scale_fingerprint(project, option),
            validate_scale,
            parse_scale,
        ))
        candidates.append((
            f"materials_{option}_analysis.json",
            [option_image],
            ANALYSIS_PROMPT,
            analysis_fingerprint(project, option),
            validate_finish,
            parse_finish,
        ))
    pending = []
    for name, images, prompt, fingerprint, validate, parse in candidates:
        saved = read(project / "state" / name)
        if saved.get("fingerprint") == fingerprint:
            validate(saved["analysis"])
        else:
            pending.append((name, images, prompt, fingerprint, parse))
    return pending


def main():
    # Linux Pods: a stopped web/CLI parent must not leave an orphan using the GPU.
    if sys.platform == 'linux' and os.getenv('STUDIO_REPORT_PARENT_PID'):
        import ctypes
        import signal
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), 'Could not attach report worker to parent')
        if os.getppid() != int(os.environ['STUDIO_REPORT_PARENT_PID']):
            raise SystemExit('Report parent stopped before worker startup')
    project = Path(sys.argv[1]).resolve()
    pending = pending_tasks(project)
    if not pending:
        return
    import torch
    from PIL import Image
    from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():
        raise ReportError('gpu_unsupported')
    data = Path(os.getenv('DATA_DIR', '/workspace/elevation-data'))
    path = Path(os.getenv('QWEN_VL_MODEL_DIR', str(data / 'models/qwen3-vl-8b-instruct')))
    if not (path / 'config.json').is_file():
        for cand in (Path('/models/models/qwen3-vl-8b-instruct'), Path('/models/qwen3-vl-8b-instruct')):
            if (cand / 'config.json').is_file():
                path = cand
                break
    if not (path / 'config.json').is_file():
        raise ReportError('model_missing')
    from studio.gpu_handoff import require_gpu_memory
    require_gpu_memory(torch, 22 * 1024**3)
    processor = AutoProcessor.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = Qwen3VLForConditionalGeneration.from_pretrained(
        path, dtype=torch.bfloat16, device_map={'': 'cuda'}, attn_implementation='sdpa',
        local_files_only=True, trust_remote_code=False)
    model.eval()
    for name, paths, prompt, fingerprint, parse in pending:
        images = []
        for image_path in paths:
            with Image.open(image_path) as source:
                image = source.convert('RGB')
                image.thumbnail((1280, 1280))
                images.append(image)

        def generate(instruction):
            # Both 7 ft door scale and material coverage run directly on the final option image.
            content = [{'type': 'image'} for _ in images] + [{'type': 'text', 'text': instruction}]
            messages = [{'role': 'user', 'content': content}]
            template = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
            inputs = processor(text=[template], images=images, return_tensors='pt',
                               min_pixels=256 * 32 * 32, max_pixels=1280 * 1280).to(model.device)
            inputs.pop('token_type_ids', None)
            with torch.inference_mode():
                generated = model.generate(**inputs, max_new_tokens=3000, do_sample=False)
            return processor.batch_decode(generated[:, inputs.input_ids.shape[1]:],
                                          skip_special_tokens=True, clean_up_tokenization_spaces=False)[0]

        analysis = validated_reply(generate, parse, prompt, project, name)
        atomic_json(project / 'state' / name,
                    {'fingerprint': fingerprint, 'model': MODEL_ID, 'analysis': analysis})
        torch.cuda.empty_cache()
        print(f'Validated {name}', flush=True)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        import traceback
        if len(sys.argv) > 1:
            atomic_json(Path(sys.argv[1]) / 'state/report_worker_error.json',
                        {'run_id': os.getenv('STUDIO_REPORT_RUN_ID'), 'code': error_code(exc)})
        traceback.print_exc()
        sys.exit(1)
