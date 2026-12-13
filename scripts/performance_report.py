#!/usr/bin/env python3
"""Read-only performance evidence. No model loading, cleanup or configuration changes."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import subprocess


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project',type=Path)
    args=parser.parse_args()
    try:
        run=subprocess.run(['nvidia-smi','--query-gpu=name,driver_version,memory.total,memory.used,utilization.gpu,power.draw','--format=csv'],capture_output=True,text=True,timeout=10)
        print(run.stdout.strip() or 'GPU query failed')
    except (OSError,subprocess.TimeoutExpired):print('nvidia-smi unavailable')
    print('Environment precision:',os.getenv('QWEN2511_PRECISION','bf16 (default)'))
    print('Environment design steps:',os.getenv('QWEN2511_DESIGN_STEPS','40 (default)'))
    if not args.project:return
    root=args.project.resolve()
    cfg=json.loads((root/'project.json').read_text())
    print('Saved project sampling:',json.dumps(cfg.get('sampling',{}),sort_keys=True))
    print('Working size:',cfg.get('working_size'))
    print('Saved workflows (these take precedence on resume):')
    for path in sorted((root/'state').glob('*_workflow.json')):
        graph=json.loads(path.read_text());sampling=[];precisions=[]
        for node in graph.values():
            inputs=node.get('inputs',{})
            if 'steps' in inputs:sampling.append({'node':node.get('class_type'),'steps':inputs['steps']})
            if node.get('class_type')=='StudioPrecisionLoader':precisions.append(inputs.get('precision'))
        print(path.name,json.dumps({'sampling':sampling,'precision':precisions}))
    counts=defaultdict(int);seconds=defaultdict(float)
    log=root/'gpu_execution.jsonl'
    if log.exists():
        for line in log.read_text().splitlines():
            try:entry=json.loads(line)
            except ValueError:continue
            stage=entry.get('stage','unknown');counts[stage]+=1;seconds[stage]+=float(entry.get('seconds',0) or 0)
        print('Recorded invocation totals across ALL attempts/resumes; not a single-run benchmark:')
        for stage in counts:print(f'{stage}: {counts[stage]} calls, {seconds[stage]:.2f}s')
    log=root/'v18_analysis.log'
    if log.exists():
        loads=[]
        for line in log.read_text().splitlines():
            try:entry=json.loads(line)
            except ValueError:continue
            if isinstance(entry,dict) and 'load_seconds' in entry:loads.append(entry)
        print('Vision loads:',len(loads),'CPU loads:',sum(x.get('device')=='cpu' for x in loads))
        print('Total recorded vision model load seconds:',round(sum(x['load_seconds'] for x in loads),2))
    print('No checkpoint files, prompts, credentials or raw vision replies were printed.')

if __name__=='__main__':main()
