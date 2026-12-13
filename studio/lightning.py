import copy
import json
import shutil
import time

def run_wan_job(backend, project, g, execute):
    state=(project/'state')/'showcase_forward.json'
    workflow=(project/'state')/'showcase_forward_workflow.json'
    if workflow.exists():g=json.loads(workflow.read_text())
    while True:
        try:
            execute(g)
            return
        except RuntimeError as exc:
            saved=json.loads(state.read_text()) if state.exists() else {}
            if saved.get('status')!='FAILED' or not any(s in str(exc).lower() for s in ('out of memory','cudaoutofmemory')):
                raise
            swap=g['525']['inputs']['blocks_to_swap']
            if swap>=8:raise
            if not backend.idle():raise
            folder=project/'attempt_history/video_oom';folder.mkdir(parents=True,exist_ok=True)
            for path in (state,workflow):
                if path.exists():shutil.move(str(path),str(folder/(str(time.time_ns())+'-'+path.name)))
            backend.release()
            g=copy.deepcopy(g);g['525']['inputs']['blocks_to_swap']=4 if swap==0 else 8
            from wan.handler import sampling_nodes
            for key in sampling_nodes(g):g[key]['inputs']['force_offload']=True
