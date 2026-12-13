#!/usr/bin/env python3
"""Small localization models in the same persistent data volume as existing weights."""
import os
import importlib.util
from pathlib import Path
if os.getenv('HF_HUB_ENABLE_HF_TRANSFER','').upper() in ('1','ON','YES','TRUE') and importlib.util.find_spec('hf_transfer') is None:
    os.environ['HF_HUB_ENABLE_HF_TRANSFER']='0'
from huggingface_hub import snapshot_download, HfApi
import json


def main():
    root=Path(os.getenv('DATA_DIR','/workspace/elevation-data'))/'models'
    for name,repo in [('grounding-dino-tiny','IDEA-Research/grounding-dino-tiny'),('sam-vit-base','facebook/sam-vit-base')]:
        target=root/name;target.mkdir(parents=True,exist_ok=True)
        version=target/'studio_revision.json'
        revision=json.loads(version.read_text())['revision'] if version.is_file() else HfApi().model_info(repo).sha
        snapshot_download(repo,revision=revision,local_dir=target,allow_patterns=['*.json','*.safetensors','*.txt','*.model'])
        version.write_text(json.dumps({'repo':repo,'revision':revision},indent=2))
        print('Ready:',name,revision,flush=True)

if __name__=='__main__': main()
