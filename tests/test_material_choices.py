import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from studio import v22, workflows, prompts_v18
from studio.quality import evaluate_material_pass


class MaterialChoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.project = self.root / 'project'
        self.project.mkdir()
        catalog = {}
        for family in ('wood','acp','marble'):
            catalog[family] = []
            for i in range(3):
                name = f'{family}-{i}'
                Image.new('RGB',(64,64),(20+i*80,50,80)).save(self.root / f'{name}.png')
                catalog[family].append({'id':name,'name':name,'path':f'{name}.png'})
        (self.root/'products').mkdir()
        (self.root/'products/catalog.json').write_text(json.dumps(catalog))
        p = patch('studio.pipeline.ROOT', self.root)
        p.start()
        self.addCleanup(p.stop)
        self.cfg = {'seed':42,'material_revision':1,'direct_material_options':{}}

    def select(self, spec, **kwargs):
        v22.apply_custom_sku_selection(self.project, self.cfg, spec, **kwargs)
        return self.cfg['direct_material_options']

    def test_missing_and_explicit_auto_choose_all_families_reproducibly(self):
        missing = copy.deepcopy(self.select({}))
        explicit = self.select({'primary_wood':'auto','primary_acp':'auto','marble':'auto'})
        self.assertEqual(missing, explicit)
        for rows in explicit.values():
            self.assertEqual([r['family'] for r in rows],['wood','acp','marble'])

    def test_mixed_auto_exact_and_none(self):
        rows = self.select({'primary_wood':'auto','primary_acp':'acp-2','marble':None})
        for option in rows.values():
            self.assertEqual([r['family'] for r in option],['wood','acp'])
            self.assertEqual(option[1]['id'],'acp-2')
        partial = self.select({'primary_wood':'wood-1'})
        self.assertTrue(all(len(rows)==3 and rows[0]['id']=='wood-1' for rows in partial.values()))

    def test_all_none_builds_paint_only_graph_without_fake_product_inputs(self):
        rows = self.select({'primary_wood':None,'primary_acp':'none','marble':None})
        self.assertEqual(rows, {'1':[],'2':[]})
        prompt = prompts_v18.v22_single_pass_material_prompt([])
        g = workflows.v22_material_pass_graph('design.png',[],prompt,42,'test',steps=50)
        self.assertEqual(len([n for n in g.values() if n['class_type']=='LoadImage']),1)
        self.assertNotIn('<image2>',prompt)
        self.assertEqual(g['9']['inputs']['steps'],50)

    def test_changing_sku_changes_the_actual_reference_bytes(self):
        first = self.select({'wood':'wood-0','acp':None,'marble':None})['1'][0]
        second = self.select({'wood':'wood-2','acp':None,'marble':None})['1'][0]
        self.assertNotEqual(first['reference'],second['reference'])
        self.assertNotEqual(first['reference_sha256'],second['reference_sha256'])
        with Image.open(self.project / second['reference']) as image:
            self.assertEqual(image.getpixel((0,0)),(180,50,80))

    def test_per_option_and_null_do_not_fall_through_to_alias(self):
        initial = copy.deepcopy(self.select({}))
        result = self.select({'1':{'primary_wood':None,'wood':'wood-2','acp':None,'marble':None}})
        self.assertEqual(result['1'],[])
        self.assertEqual(result['2'],initial['2'])

    def test_invalid_sku_does_not_partially_update_options(self):
        initial = copy.deepcopy(self.select({}))
        with self.assertRaisesRegex(ValueError,'Unknown marble'):
            self.select({'wood':'wood-1','marble':'does-not-exist'})
        self.assertEqual(self.cfg['direct_material_options'],initial)

    def test_none_does_not_bill_any_catalog_product(self):
        self.select({'wood':None,'acp':None,'marble':None})
        self.assertEqual(v22.build_material_placement_plan(self.project,self.cfg,1)['assignments'],[])

    def test_unchanged_paint_only_requires_review_but_selected_sku_still_fails(self):
        image = self.root/'wood-0.png'
        self.assertEqual(evaluate_material_pass(image,image,image,'paint',require_change=False)['review_status'],'REVIEW_REQUIRED')
        self.assertEqual(evaluate_material_pass(image,image,image,'material')['review_status'],'FAILED')

    def test_all_none_quotation_has_no_fake_sku_rows(self):
        from studio.quotation.service import generate_project_quotation
        from bs4 import BeautifulSoup
        cfg={'generation_mode':v22.MODE,'selected':1,'direct_material_options':{'1':[]},'video':{'combined_seconds':27.95}}
        (self.project/'project.json').write_text(json.dumps(cfg))
        (self.project/'material_inputs_1.json').write_text(json.dumps({'products':[]}))
        for name in ('original.png','selected_final.png'):
            Image.new('RGB',(64,64),'white').save(self.project/name)
        (self.project/'showcase_combined.mp4').write_bytes(b'placeholder video for HTML embedding test')
        output=generate_project_quotation(self.project,{'client_name':'Test client','user_id':'T1','site':'Test site'})
        soup=BeautifulSoup(output.read_text(encoding='utf-8'),'html.parser')
        table=soup.select_one('.page-2 .bo-table')
        self.assertIn('no catalog cladding selected',table.get_text())
        self.assertEqual(table.select('tr.item-row'),[])
