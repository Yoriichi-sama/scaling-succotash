#!/usr/bin/env python3
"""Non-generating Pod preflight. Never downloads or deletes weights."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))

def main():
    import torch
    from studio.comfy import ComfyClient
    from studio.workflows import required_classes
    errors=[]
    if not torch.cuda.is_available(): errors.append('CUDA is unavailable')
    else:
        print('GPU:',torch.cuda.get_device_name(0))
        print('VRAM GiB:',round(torch.cuda.get_device_properties(0).total_memory/1024**3,1))
    try:
        ComfyClient(os.getenv('COMFYUI_URL','http://127.0.0.1:8188')).preflight(required_classes()+['StudioPrecisionLoader','StudioStageInput','StudioSamplerInput','RepeatLatentBatch','StudioTelemetryImage'])
    except Exception as exc: errors.append(str(exc))
    if errors: raise SystemExit('\n'.join(errors))
    print('Preflight passed. This checks installation, not generated-image quality or FP32 fit during sampling.')

if __name__=='__main__':main()
