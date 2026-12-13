from pathlib import Path
import os, sys, json, time, tempfile
sys.path[:0]=[str(Path.cwd()),str(Path('tests').resolve())]
from unittest.mock import patch
from test_wan_r8_quality import WanR8Tests, Backend
from studio import wan_pod
from studio.video_processing import probe
from studio.storage import digest
t=WanR8Tests()
t.setUp()
try:
    t.patches[1].stop()
    backend=Backend()
    start=time.monotonic()
    info=wan_pod.generate(backend,t.source,t.job,progress=lambda msg: print(msg,flush=True))
    delivery=probe(t.job/"showcase_combined.mp4")
    assert info["status"]=="COMPLETED" and len(backend.calls)==2
    assert delivery["frames"]==381 and delivery["fps"]==24
    assert wan_pod.verified_video(t.job,t.source)
    print(json.dumps({"inference":"simulated with moving synthetic fixture", "elapsed":round(time.monotonic()-start,1),"framing":info["framing"], "final_screen":info["final_screen"], "delivery":delivery},default=str))
finally:
    t.doCleanups()
