import itertools
import json
import re
from pathlib import Path
from PIL import Image, ImageDraw
import pytest
from studio.prompts_v18 import v22_single_pass_material_prompt
from studio.quality import document_layout_warning, evaluate_material_pass, compare_images
from studio.webapp import FILES, STAGES, make_handler
from studio import workflows

ROOT = Path(__file__).resolve().parents[1]

@pytest.mark.parametrize('families', [c for n in range(1,4) for c in itertools.combinations(('wood','acp','marble'),n)])
def test_plain_prompt_is_bounded_and_references_only_selected(families):
    rows = [{'family':fam,'product_id':'UNIQUE-SKU-123','product_name':'TEXT LABEL XYZ','architectural_location':'ACTION=REPLACE: arbitrary vision instructions'} for fam in families]
    p = v22_single_pass_material_prompt(rows, protected_regions=['RAW VISION LABEL'])
    assert len(p.split()) <= 100
    assert '\n' not in p and 'ACTION=' not in p
    assert 'UNIQUE-SKU' not in p and 'TEXT LABEL' not in p and 'RAW VISION' not in p
    assert set(re.findall(r'<image\d+>',p)) == {f'<image{i}>' for i in range(1,2+len(families))}
    g=workflows.v22_material_pass_graph('building.png',[f+'.png' for f in families],p,777,'test',steps=50)
    assert g['9']['inputs']['cfg']==1.0
    assert g['7']['inputs']['negative_prompt']==''
    assert len([k for k in g['7']['inputs'] if k.startswith('images.image_')])==len(families)+1


def test_document_layout_nonblocking(tmp_path):
    base = tmp_path/'base.png'; result=tmp_path/'candidate.png'
    Image.new('RGB',(1024,768),(95,119,141)).save(base)
    canvas=Image.new('RGB',(1024,768),'white')
    canvas.paste(Image.open(base).resize((735,447)),(0,0))
    draw=ImageDraw.Draw(canvas)
    for y in range(20,430,22):draw.text((750,y),'sample text',fill='black')
    canvas.save(result)
    assert 'document-style' in document_layout_warning(base,result)
    qc=evaluate_material_pass(base,result,base,'option_1')
    assert qc['review_status']=='REVIEW_REQUIRED'
    assert compare_images(base,result)['status']=='review_needed'
    assert result.is_file()
    assert not document_layout_warning(result,result)


def test_separate_image_and_video_runtime_and_frontend():
    assert len(json.loads((ROOT/'models.json').read_text()))==6
    assert not any('wan' in r['file'].lower() for r in json.loads((ROOT/'models.json').read_text()))
    docker=(ROOT/'Dockerfile').read_text()
    assert 'scripts/install_wan_nodes.sh' in docker and 'COPY wan/' in docker and '.venv-vl' not in docker
    assert len(json.loads((ROOT/'wan/models.json').read_text())) == 7
    html=(ROOT/'web/index.html').read_text(); js=(ROOT/'web/app.js').read_text()
    assert len(re.findall(r'data-create-case=',html))==7
    assert not any(id_ in html for id_ in ['video-form','materials-form','quotation-form'])
    assert not (set(re.findall(r'''\$\(['"]([^'"]+)['"]\)''',js))-set(re.findall(r'id="([^"]+)"',html)))
    assert all(not name.endswith('.mp4') for name in FILES)
    assert len(STAGES)==5


def test_http_removed_actions_and_files(tmp_path):
    import requests, threading
    from http.server import ThreadingHTTPServer
    from studio.webapp import StudioManager
    manager=StudioManager(tmp_path)
    server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(manager,''))
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    url=f'http://127.0.0.1:{server.server_port}/'
    try:
        for action in ('video','report','quotation'):
            response=requests.post(url+'api/projects/fake/'+action,json={},headers={'X-Studio-Request':'1'},timeout=3)
            assert response.status_code==404
        assert requests.get(url+'files/fake/showcase.mp4',timeout=3).status_code==404
        assert 'V22 R17' in requests.get(url,timeout=3).text
    finally:
        server.shutdown();server.server_close();thread.join(3)
