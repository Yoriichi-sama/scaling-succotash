#!/usr/bin/env python3
"""Update only performance preferences; never rewrite saved projects or weights."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
import shutil


def enable(root, steps=40, direct=False):
    if not 20 <= steps <= 100:
        raise ValueError('Design steps must be between 20 and 100')
    root=Path(root)
    path=root/'.env'
    source=path if path.exists() else root/'.env.example'
    text=source.read_text()
    settings={'QWEN2511_PRECISION':'bf16','QWEN2511_DESIGN_STEPS':str(steps),'STUDIO_GPU_HANDOFF_TIMEOUT':'90'}
    if direct: settings.update(STUDIO_GENERATION_MODE='direct', MATERIAL_REPORTS='1', STUDIO_DESIGN_BATCH_SIZE='1')
    lines=[line for line in text.splitlines() if not any(re.match(r'^\s*(?:export\s+)?'+key+r'\s*=',line) for key in settings)]
    content='\n'.join(lines)+'\n'+''.join(f'{key}={value}\n' for key,value in settings.items())
    if path.exists() and content==text:
        return None
    backup=None
    if path.exists():
        backup=root/('.env.backup-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
        shutil.copy2(path,backup);backup.chmod(0o600)
    import os, tempfile
    descriptor, name=tempfile.mkstemp(prefix='.env-update-',dir=root)
    try:
        with os.fdopen(descriptor,'w') as stream:stream.write(content)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)
    return backup


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--design-steps',type=int,default=40)
    args=parser.parse_args()
    root=Path(__file__).resolve().parents[1]
    backup=enable(root,args.design_steps)
    if backup:print('Previous environment saved as',backup.name)
    print(f'New projects: Qwen2511 BF16, {args.design_steps} design steps; cleanup 25, material passes 50 unchanged.')
    print('Restart both start.sh and run.sh. Use a new upload or Generate 2 new designs.')
    print('Resume preserves the old project settings and does NOT switch an FP32 project to BF16.')

if __name__=='__main__':main()
