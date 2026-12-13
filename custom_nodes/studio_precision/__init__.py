"""Model-specific diffusion precision; never changes global Qwen 2.1/WAN dtype."""
import time
import logging
import torch
import comfy.sd
import folder_paths

class StudioPrecisionLoader:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'unet_name': (folder_paths.get_filename_list('diffusion_models'),),
                             'precision': (['fp32', 'bf16'],)}}
    RETURN_TYPES = ('MODEL',)
    FUNCTION = 'load'
    CATEGORY = 'studio/loaders'

    def load(self, unet_name, precision):
        started = time.monotonic()
        dtype = {'fp32': torch.float32, 'bf16': torch.bfloat16}[precision]
        path = folder_paths.get_full_path_or_raise('diffusion_models', unet_name)
        model = comfy.sd.load_diffusion_model(path, model_options={'dtype': dtype})
        actual = model.model.get_dtype()
        compute = getattr(model.model, 'manual_cast_dtype', None)
        if actual != dtype or (compute is not None and compute != dtype):
            raise RuntimeError(f'Requested {precision}, loader returned {actual}; refusing a silent precision change')
        logging.info('STUDIO_MODEL_LOAD file=%s dtype=%s seconds=%.3f', unet_name, actual, time.monotonic()-started)
        return (model,)

NODE_CLASS_MAPPINGS = {'StudioPrecisionLoader': StudioPrecisionLoader}
NODE_DISPLAY_NAME_MAPPINGS = {'StudioPrecisionLoader': 'Studio per-model precision'}

# Instrument inside Comfy's CUDA process; host-side polling cannot see short allocation peaks.
_STAGE_STARTS = {}

class StudioStageInput:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'image': ('IMAGE',), 'stage': ('STRING',), 'seed': ('INT', {'default':0,'min':0,'max':2**64-1})}}
    RETURN_TYPES = ('IMAGE',)
    FUNCTION = 'begin'
    CATEGORY = 'studio/diagnostics'
    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return float('nan')  # Instrument every submitted job; model loaders remain cacheable.
    def begin(self, image, stage, seed):
        if torch.cuda.is_available():
            torch.cuda.reset_peak_memory_stats()
        _STAGE_STARTS[stage] = time.monotonic()
        return (image,)

class StudioTelemetryImage:
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'image': ('IMAGE',), 'stage': ('STRING',)}}
    RETURN_TYPES = ('IMAGE',)
    FUNCTION = 'finish'
    CATEGORY = 'studio/diagnostics'
    def finish(self, image, stage):
        import hashlib, json, os
        from pathlib import Path
        start = _STAGE_STARTS.pop(stage, None)
        record = {'stage': stage, 'execution_seconds': time.monotonic()-start if start is not None else None,
                  'peak_allocated_bytes': torch.cuda.max_memory_allocated() if torch.cuda.is_available() else None,
                  'peak_reserved_bytes': torch.cuda.max_memory_reserved() if torch.cuda.is_available() else None,
                  'scope': 'ComfyUI CUDA allocator; external process allocations excluded'}
        try:
            folder = Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'gpu-telemetry'
            folder.mkdir(parents=True, exist_ok=True)
            with (folder/(hashlib.sha256(stage.encode()).hexdigest()+'.jsonl')).open('a') as stream:
                stream.write(json.dumps(record)+'\n')
        except OSError:
            logging.exception('Could not persist stage telemetry')
        logging.info('STUDIO_GPU_STAGE %s', json.dumps(record))
        return (image,)

NODE_CLASS_MAPPINGS.update({'StudioStageInput': StudioStageInput, 'StudioTelemetryImage': StudioTelemetryImage})
NODE_DISPLAY_NAME_MAPPINGS.update({'StudioStageInput':'Studio begin stage', 'StudioTelemetryImage':'Studio record GPU peak'})


class StudioSamplerInput(StudioStageInput):
    @classmethod
    def INPUT_TYPES(cls):
        return {'required': {'latent': ('LATENT',), 'stage': ('STRING',),
                             'seed': ('INT', {'default':0,'min':0,'max':2**64-1})}}
    RETURN_TYPES = ('LATENT',)
    def begin(self, latent, stage, seed):
        return super().begin(latent, stage, seed)

NODE_CLASS_MAPPINGS['StudioSamplerInput'] = StudioSamplerInput
NODE_DISPLAY_NAME_MAPPINGS['StudioSamplerInput'] = 'Studio begin sampling'


class StudioQwen21SigmaScheduler:
    """Qwen 2.1 flow-matching sigma scheduler supporting fixed (0.69) and Diffusers dynamic shift."""
    @classmethod
    def INPUT_TYPES(cls):
        return {
            'required': {
                'steps': ('INT', {'default': 50, 'min': 1, 'max': 200}),
                'width': ('INT', {'default': 1280, 'min': 64, 'max': 4096}),
                'height': ('INT', {'default': 960, 'min': 64, 'max': 4096}),
                'mode': (['fixed', 'dynamic'],),
            }
        }
    RETURN_TYPES = ('SIGMAS',)
    FUNCTION = 'build'
    CATEGORY = 'studio/sampling'

    def build(self, steps, width, height, mode):
        import math
        if mode == 'dynamic':
            tokens = (width / 16.0) * (height / 16.0)
            mu = 0.5 + (0.4 * (tokens - 256.0)) / (8192.0 - 256.0)
        else:
            mu = 0.69
        exp_mu = math.exp(mu)
        sigmas = []
        for i in range(steps):
            t = 1.0 - (i / float(steps))
            if t <= 0.0:
                sigmas.append(0.0)
            elif t >= 1.0:
                sigmas.append(1.0)
            else:
                sigmas.append(exp_mu / (exp_mu + (1.0 / t - 1.0)))
        if mode == 'dynamic' and steps > 1:
            factor = (1.0 - sigmas[-1]) / (1.0 - 0.02)
            sigmas = [1.0 - (1.0 - s) / factor for s in sigmas]
            sigmas[-1] = 0.02
        sigmas.append(0.0)
        return (torch.tensor(sigmas, dtype=torch.float32),)

NODE_CLASS_MAPPINGS['StudioQwen21SigmaScheduler'] = StudioQwen21SigmaScheduler
NODE_DISPLAY_NAME_MAPPINGS['StudioQwen21SigmaScheduler'] = 'Studio Qwen 2.1 Sigma Scheduler'
