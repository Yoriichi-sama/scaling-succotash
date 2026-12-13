"""CPU-only regression: genuine H.264 encodes, mocked WAN inference."""
import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch
import numpy as np
import cv2
from PIL import Image
from studio import wan_pod, wan_arc
from studio.wan_quality import prepare_image, assess_camera_motion
from studio.storage import atomic_json, digest
from studio.video_processing import probe
cv2.setNumThreads(1)


class Backend:
    def __init__(self, mode='moving'):
        self.mode=mode; self.calls=[]; self.path=None
    def upload(self,path):
        self.path=Path(path);return 'prepared.png'
    def execute(self,g,destination,checkpoint,**kwargs):
        self.calls.append(g)
        base=cv2.imread(str(self.path)); h,w=base.shape[:2]
        direction=1 if '/left/' in g['131']['inputs']['filename_prefix'] else -1
        frames=g['541']['inputs']['num_frames']
        cmd=['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','bgr24','-s',f'{w}x{h}','-r','16','-i','-','-an','-c:v','libx264','-threads','2','-pix_fmt','yuv420p',str(destination)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE) as proc:
            for i in range(frames):
                dx=direction*.055*w*i/(frames-1) if self.mode=='moving' else 0
                if self.mode=='same_direction': dx=.055*w*i/(frames-1)
                frame=cv2.warpAffine(base,np.float32([[1,0,dx],[0,1,0]]),(w,h),borderMode=cv2.BORDER_REFLECT)
                proc.stdin.write(frame.tobytes())
            proc.stdin.close()
            if proc.wait(timeout=30): raise RuntimeError('fixture encode failed')
        atomic_json(checkpoint,{'status':'COMPLETED','sha256':digest(destination)})
    def release_after_job(self): pass


class WanR8Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'input.png'
        rng=np.random.default_rng(54);base=rng.integers(35,210,(240,384,3),dtype=np.uint8)
        base=cv2.GaussianBlur(base,(3,3),0)
        for x in range(20,370,32):
            for y in range(15,230,30): cv2.rectangle(base,(x,y),(x+19,y+18),(20,20,20),2)
        cv2.imwrite(str(self.source),base)
        self.job=self.root/'job'
        # smaller real encode for fast CPU tests; production defaults are untouched
        self.real_prepare=prepare_image
        self.patches=[patch.object(wan_pod,'preflight'),patch.object(wan_pod,'prepare_image',side_effect=lambda a,b:self.real_prepare(a,b,max_pixels=224*144))]
        for p in self.patches:p.start();self.addCleanup(p.stop)
    def test_portrait_and_landscape_no_crop(self):
        for w,h in ((300,900),(900,300),(600,600),(832,480)):
            inp=self.root/f'{w}-{h}.png';out=self.root/'prepared.png'
            Image.new('RGB',(w,h),(100,130,160)).save(inp)
            d=prepare_image(inp,out);self.assertEqual(d['original_size'],[w,h]);self.assertLessEqual(d['width']*d['height'],832*480)
            self.assertEqual(d['width']%32,0);self.assertEqual(d['height']%32,0)
            _,_,nw,nh=d['content_box'];self.assertAlmostEqual(nw/nh,w/h,delta=.03)
    def test_real_pipeline_and_cache(self):
        backend=Backend();result=wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertEqual(result['status'],'COMPLETED');self.assertEqual(len(backend.calls),2)
        self.assertEqual((result['frames'],result['fps']),(381,24));self.assertTrue(wan_pod.verified_video(self.job,self.source))
        again=wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertEqual(again['sha256'],result['sha256']);self.assertEqual(len(backend.calls),2)
        (self.job/'showcase_combined.mp4').write_bytes(b'corrupt');self.assertFalse(wan_pod.verified_video(self.job,self.source))
        recovered=wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertEqual(recovered['status'],'COMPLETED');self.assertEqual(len(backend.calls),2)
    def test_static_retry_budget_and_no_publish(self):
        backend=Backend('static')
        with self.assertRaisesRegex(RuntimeError,'two attempts'):wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertEqual(len(backend.calls),2);self.assertFalse((self.job/'showcase_combined.mp4').exists())
        with self.assertRaisesRegex(RuntimeError,'Resume / retry'):wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertEqual(len(backend.calls),2)
        with self.assertRaisesRegex(RuntimeError,'two attempts'):wan_pod.generate(backend,self.source,self.job,retry_failed=True,progress=lambda m:None)
        self.assertEqual(len(backend.calls),4)
    def test_identical_direction_rejected(self):
        backend=Backend('same_direction')
        with self.assertRaisesRegex(RuntimeError,'Final loop screening failed'):wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertFalse((self.job/'showcase_combined.mp4').exists())
    def test_invalid_source(self):
        self.source.write_bytes(b'invalid');backend=Backend()
        with self.assertRaises(Exception):wan_pod.generate(backend,self.source,self.job,progress=lambda m:None)
        self.assertFalse(backend.calls)
if __name__=='__main__':unittest.main()
