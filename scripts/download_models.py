"""Persistent models; authorized source overrides and recorded checkpoint identity."""
import sys
import hashlib
import importlib.util
import json
import os
import shutil
from pathlib import Path
if os.getenv('HF_HUB_ENABLE_HF_TRANSFER','').upper() in ('1','ON','YES','TRUE') and importlib.util.find_spec('hf_transfer') is None:
    os.environ['HF_HUB_ENABLE_HF_TRANSFER']='0'
    print('hf_transfer is unavailable; using the standard downloader.',flush=True)
from huggingface_hub import hf_hub_download, HfApi
ROOT=Path(__file__).resolve().parents[1]


def checksum(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(16*1024*1024),b''): value.update(chunk)
    return value.hexdigest()


def validate_checkpoint(path):
    """Detect truncated safetensors cheaply, independently of digest policy."""
    size = path.stat().st_size
    try:
        with path.open("rb") as stream:
            n = int.from_bytes(stream.read(8), "little")
            if not 2 < n <= min(100_000_000, size-8):
                raise ValueError
            header = json.loads(stream.read(n))
        offsets = sorted(v["data_offsets"] for k, v in header.items() if k != "__metadata__")
        end = 0
        for start, stop in offsets:
            if type(start) is not int or type(stop) is not int or start != end or stop < start:
                raise ValueError
            end = stop
        if not end or end + n + 8 != size:
            raise ValueError
    except (AttributeError, TypeError, ValueError, KeyError) as exc:
        raise RuntimeError(f"Invalid or truncated checkpoint {path.name}. Replace this file and retry.") from exc

def main(video=False):
    models=json.loads((ROOT/("wan/models.json" if video else "models.json")).read_text())
    data_default = "/runpod-volume/elevation-data" if Path("/runpod-volume").is_dir() and not Path("/workspace").is_dir() else "/workspace/elevation-data"
    root=Path(os.getenv('DATA_DIR',data_default))/'models';root.mkdir(parents=True,exist_ok=True)
    search_roots = [Path(p) for p in (os.getenv("MODEL_CACHE_DIRS", "").split(":") if os.getenv("MODEL_CACHE_DIRS") else []) if p] + [
        Path("/runpod-volume/elevation-data/models"),
        Path("/runpod-volume/models"),
        Path("/workspace/elevation-data/models"),
        Path("/workspace/models"),
        Path("/models/models"),
        Path("/models"),
    ]
    inventory_path=root/('wan_model_inventory.json' if video else 'studio_model_inventory.json')
    inventory=json.loads(inventory_path.read_text()) if inventory_path.exists() else {}
    api=HfApi(); revisions={}
    for spec in models:
        item=dict(spec);name=Path(item['file']).name
        is21=item['repo']=='Comfy-Org/Qwen-Image-2.1'
        if is21:
            item['repo']=os.getenv('QWEN21_REPO',item['repo'])
            item['revision']=os.getenv('QWEN21_REVISION',item.get('revision','main'))
        target=root/item['folder']/name;target.parent.mkdir(parents=True,exist_ok=True)
        key=item['folder']+'/'+name
        local=Path(os.environ['QWEN21_LOCAL_DIR'])/name if is21 and os.getenv('QWEN21_LOCAL_DIR') else None
        previous=inventory.get(key,{})
        if not (target.is_file() and target.stat().st_size>0):
            for sroot in search_roots:
                cand = sroot / item['folder'] / name
                if not cand.is_file():
                    cand = sroot / name
                if cand.is_file() and cand.stat().st_size > 0 and cand.resolve() != target.resolve():
                    try:
                        target.symlink_to(cand.resolve())
                    except OSError:
                        shutil.copy2(cand, target)
                    break
        if target.is_file() and target.stat().st_size>0:
            print('Using existing:',name,flush=True)
            origin=previous.get('source','pre-existing checkpoint; upstream revision unknown')
            revision=previous.get('revision')
        elif local is not None:
            if not local.is_file(): raise FileNotFoundError(f'Authorized checkpoint is missing: {local}')
            temporary=target.with_suffix('.safetensors.part');shutil.copyfile(local,temporary);temporary.replace(target)
            origin='user-supplied local checkpoint';revision=None
        else:
            revision_key=(item['repo'],item.get('revision','main'))
            if revision_key not in revisions:
                revisions[revision_key]=api.model_info(item['repo'],revision=revision_key[1]).sha
            revision=revisions[revision_key]
            print('Downloading:',name,flush=True)
            dl_dir = root/'.downloads'/item['repo'].replace('/','--')
            downloaded=Path(hf_hub_download(repo_id=item['repo'],filename=item['file'],revision=revision,
                              local_dir=dl_dir))
            downloaded.replace(target);origin=item['repo']
            shutil.rmtree(dl_dir, ignore_errors=True)
        validate_checkpoint(target)
        stat=target.stat()
        # Compute once, or when file identity changes; no repeated 100 GB hashing on startup.
        identity=(stat.st_size,stat.st_mtime_ns)
        old_identity=(previous.get('bytes'),previous.get('mtime_ns'))
        sha=previous.get('sha256') if identity==old_identity else None
        skip = os.getenv('SKIP_MODEL_SHA256', '0') == '1'
        if not sha or (not skip and sha.startswith('size:')):
            if skip:
                sha = f'size:{stat.st_size}'
            else:
                print('Recording checkpoint SHA-256:',name,flush=True);sha=checksum(target)
        inventory[key]={'source':origin,'revision':revision,'bytes':stat.st_size,'mtime_ns':stat.st_mtime_ns,'sha256':sha}
        temp=inventory_path.with_suffix('.json.tmp');temp.write_text(json.dumps(inventory,indent=2));temp.replace(inventory_path)
    print(f'All {len(models)} model files are present. Existing weights were preserved.',flush=True)

if __name__=='__main__': main(video='--wan' in sys.argv[1:])
