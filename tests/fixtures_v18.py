"""GPU calls simulated explicitly. FFmpeg reversal test uses real encoded video."""
import base64
import hashlib
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from studio import prompts, workflows, v18
from studio.prompts_v18 import design_prompt, DEFAULT_PROMPT, DEFAULT_NEGATIVE
from studio.pipeline import Pipeline, create_project, create_design_variation
from studio.comfy import ComfyClient
from studio.settings import V18_PIPELINE
from studio.storage import atomic_json, digest
from studio.localization import partition, crop_context, composite
from studio.materials import assign_regions
from studio.vision_runtime import passed
from studio.webapp import package_images, questionnaire, StudioManager, make_handler
from test_pipeline import FakeComfySession, png

GOOD={'geometry_preserved':True,'fully_finished':True,'photorealistic':True,'product_matches':True,
      'region_correct':True,'realistic_installation':True,'near_duplicates':False,'confidence':'high','issues':[]}


class V18Fixture(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.catalog={}
        for kind in ('wood','marble'):
            self.catalog[kind]=[]
            for i in range(3):
                name=f'{kind}_{i}.png';(self.root/name).write_bytes(png((30+i*40,60,80),(64,64)))
                self.catalog[kind].append({'id':name,'name':name,'path':name})
        atomic_json(self.root/'products/catalog.json',self.catalog)
        atomic_json(self.root/'models.json',[])
        for name in ('studio.pipeline.ROOT','studio.v18.ROOT'):
            p=patch(name,self.root);p.start();self.addCleanup(p.stop)
        p=patch.dict(os.environ,{'STUDIO_GENERATION_MODE':'reviewed','QWEN2511_PRECISION':'fp32','QWEN2511_DESIGN_STEPS':'70','MATERIAL_REPORTS':'0'});p.start();self.addCleanup(p.stop)
        (self.root/'building.png').write_bytes(png('white',(192,160)))
        self.project=create_project(self.root/'projects/demo',self.root/'building.png','residential','modern',seed=42)
        self.backend=ComfyClient();self.backend.session=FakeComfySession();self.backend.preflight=lambda classes:None
        self.pipeline=Pipeline(self.project,self.backend)
        self.reviews=patch('studio.v18.assess',return_value=dict(GOOD));self.review=self.reviews.start();self.addCleanup(self.reviews.stop)
        p=patch('studio.v18.assess_many',side_effect=lambda root,checks: {key:self.review(root,key,images,prompt) for key,images,prompt in checks});p.start();self.addCleanup(p.stop)
        p=patch('studio.v18.invoke',side_effect=self.segment);p.start();self.addCleanup(p.stop)

    def segment(self,root,operation,request):
        self.assertEqual(operation,'segment')
        folder=Path(request['folder']);folder.mkdir(parents=True,exist_ok=True)
        candidates=[]
        for kind,boxes in [('wood',[(10,10,75,65),(100,12,140,45)]),('marble',[(30,90,95,145)])]:
            values=np.zeros((160,192),np.uint8)
            for x0,y0,x1,y1 in boxes: values[y0:y1,x0:x1]=255
            path=folder/(kind+'.png');Image.fromarray(values).save(path)
            candidates.append({'kind':kind,'mask_path':str(path),'score':.98,'sam_score':.98,'semantic_verified':True})
        return {'candidates':candidates,'models':{'detector':'mock','segmentation':'mock','semantic':'mock'}}


