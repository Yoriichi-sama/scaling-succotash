'use strict';
const $ = id => document.getElementById(id);
const state = {schema:null, file:null, preview:null, current:null, project:null, selected:null, busy:false, submitting:false, polling:false,pollErrors:0,createCase:null};
function responseDetail(result){
  const fields=[result?.error?.message,result?.error,result?.detail,result?.message,result?.msg];
  for(const value of fields){
    if(typeof value!=='string'||!value.trim()||/[<>]|Bearer\s|https?:\/\/|rpa_[A-Za-z0-9]/i.test(value))continue;
    return value.trim().replace(/\s+/g,' ').slice(0,260);
  }
  return '';
}
function apiFailure(status,detail,trace){
  const help={
    401:'Authentication required. Use the local Studio launcher or an authenticated proxy.',
    403:'Access denied. Check the endpoint and Studio permissions.',
    404:'Route unavailable. Verify the active deployment and private link.',
    411:'The proxy did not forward the upload length.',
    413:'Upload too large. Choose a smaller JPG, PNG or WebP up to 12 MB.',
    429:'Request limit reached. Wait before trying again.',
    500:'Server error. Check the worker log.',
    502:'Gateway error. Check the worker and health ports.',
    503:'Service unavailable. Check worker availability.',
    504:'Gateway timed out. Check the worker status.'
  };
  const reason=[detail,help[status]].filter(Boolean).join(' ')||'Unexpected response from the endpoint.';
  const label=status?'HTTP '+status:'Network error';
  const ref=trace&&/^[a-zA-Z0-9_-]{4,72}$/.test(trace)?' (request '+trace+')':'';
  return Object.assign(new Error(label+' — '+reason+ref),{status});
}
const api = async (path, data) => {
  const options=data===undefined?{cache:'no-store'}:{
    method:'POST',headers:{'Content-Type':'application/json','X-Studio-Request':'1'},body:JSON.stringify(data)
  };
  let response,raw;
  try{
    response=await fetch('api/'+path,options);
    raw=await response.text();
  }catch{
    throw apiFailure(0,'The connection to Studio was interrupted.');
  }
  const trace=response.headers.get('X-Studio-Request-Id')||response.headers.get('X-Request-Id');
  let result;
  try{result=JSON.parse(raw);}catch{ /* Never show an HTML proxy page in the app. */ }
  if(!response.ok){
    const error=apiFailure(response.status,responseDetail(result),trace);
    error.code=result?.code;
    throw error;
  }
  if(!result||typeof result!=='object'||Array.isArray(result)){
    throw apiFailure(response.status,'Expected a JSON object from Studio. Check your login and endpoint.',trace);
  }
  return result;
};
const finishNames={wood:'Wood',marble:'Marble',acp:'Solid Colour'};
const finishKeys={wood:'primary_wood',marble:'marble',acp:'primary_acp'};
const regenId=f=>'regen-'+finishKeys[f].replace('_','-');
const pinned={};
function activeFamilies(key){
  return Object.keys(finishNames).filter(f=>key==='all'||key?.split('-').includes(f));
}
function finishPayload(key){
  const selected=activeFamilies(key);
  if(!selected.some(f=>pinned[f]))return {random_case:key};
  return {selected_skus:Object.fromEntries(Object.keys(finishNames).map(f=>
    [finishKeys[f],selected.includes(f)?pinned[f]||'auto':null]))};
}
function thumb(src,title){
  const img=document.createElement('img');
  img.loading='lazy';img.decoding='async';img.alt=title;img.src=src;
  img.onerror=()=>{img.alt='Preview unavailable';};
  return img;
}
// Changing one sheet must not randomize other families or activate an excluded one.
// Untouched families are omitted. The worker retains each design's own saved choice.
function savedFinish(f){
  const target=$('regen-option').value;
  const choices=(target==='both'?['1','2']:[target]).map(i=>
    state.project?.selected_skus?.[i]?.find(row=>row.family===f)?.id||null);
  return choices.every(v=>v===choices[0])?choices[0]:undefined;
}
function resetRegenPicks(){
  for(const f of Object.keys(finishNames)){
    const el=$(regenId(f));
    if(!el)continue;
    // -1 is a browser-only no-selection index. No product code is reserved.
    el.selectedIndex=-1;
  }
  renderPicks(true);
}
function regenEdits(){
  const out={};
  for(const f of Object.keys(finishNames)){
    const el=$(regenId(f));
    if(!el || el.selectedIndex===-1 || !el.value)continue;
    out[finishKeys[f]]=el.value==='none'?null:el.value;
  }
  return out;
}
function renderPicks(regen=false){
  const box=$(regen?'regen-picks':'finish-picks');
  if(!box?.replaceChildren)return;
  box.replaceChildren();
  for(const f of activeFamilies(regen?'all':state.createCase)){
    const keep=regen && $(regenId(f)).selectedIndex===-1;
    const value=regen?(keep?savedFinish(f):$(regenId(f)).value):pinned[f]||'auto';
    const item=state.schema?.catalog?.[f]?.find(r=>r.value===value);
    const button=document.createElement('button');
    button.type='button';button.className='finish-row';
    if(item?.previews?.length)button.append(thumb(item.previews[0],item.label));
    else{
      const icon=document.createElement('span');icon.className='swatch-auto';
      icon.textContent=value==='none'?'–':value==='auto'?'✳':'!';button.append(icon);
    }
    const label=document.createElement('span');label.className='item-name';
    const name=document.createElement('strong');name.textContent=finishNames[f];
    const description=document.createElement('small');
    description.textContent=item?.label||(value==='auto'?'Auto · choose for me':value==='none'?'None':'Unavailable · '+value);
    if(keep)description.textContent=item?.label||(value===undefined?'Keep each design’s sheet':value||'None');
    const action=document.createElement('span');action.className='browse';action.textContent='Choose ›';
    label.append(name,description);button.append(label,action);
    button.addEventListener('click',()=>openFinishes(f,regen,value));
    box.append(button);
  }
}
function openFinishes(f,regen,value){
  const dialog=$('finish-dialog'),grid=$('swatch-grid'),search=$('finish-search');
  $('finish-title').textContent=finishNames[f];
  function draw(){
    grid.replaceChildren();
    const query=search.value.trim().toLowerCase();
    const items=state.schema.catalog[f]||[];
    function card(id,label,urls=[]){
      const button=document.createElement('button');button.type='button';button.className='swatch-card';
      button.setAttribute('aria-pressed',String(value===id));
      if(urls.length){
        const strip=document.createElement('span');strip.className='swatch-strip';
        for(const src of urls)strip.append(thumb(src,label));
        button.append(strip);
      }
      const caption=document.createElement('strong');caption.textContent=(id===value?'✓ ':'')+label;
      button.append(caption);
      button.onclick=()=>{
        if(regen){const el=$(regenId(f));el.value=id;}
        else if(id==='auto')delete pinned[f];else pinned[f]=id;
        dialog.close();renderPicks(regen);
      };
      grid.append(button);
    }
    if(!query){card('auto','Auto · choose for me');if(regen)card('none','None');}
    const filtered=items.filter(r=>r.label.toLowerCase().includes(query));
    for(const r of filtered)card(r.value,r.label,r.previews);
    if(!filtered.length){
      const empty=document.createElement('p');empty.className='field-help';
      empty.textContent=items.length?'No matching code or name.':state.schema.can_load_catalog?
        'Close this window and load the catalogue from Drive.':'No swatches available for this finish.';
      grid.append(empty);
    }
  }
  search.value='';search.oninput=draw;draw();dialog.showModal();search.focus();
}
function syncCatalogue(schema){
  const old=state.schema?.catalog;
  state.schema=schema;
  if(!$('finish-picks')?.replaceChildren)return;
  $('load-swatches').hidden=!schema.can_load_catalog;
  if(JSON.stringify(old)!==JSON.stringify(schema.catalog)){
    const choices=regenEdits();
    populateSkuSelectors(schema.catalog);
    for(const f of Object.keys(finishNames)){
      if(!(finishKeys[f] in choices)){$(regenId(f)).selectedIndex=-1;continue;}
      const value=choices[finishKeys[f]]??'none';
      if(value==='auto'||value==='none'||schema.catalog[f]?.some(r=>r.value===value))$(regenId(f)).value=value;
      else $(regenId(f)).selectedIndex=-1;
    }
    renderPicks();renderPicks(true);
  }
}
function missingMaterials(schema,key){
  if(!schema?.catalog || schema.catalog_download_pending)return [];
  const families=key==='all'?['wood','acp','marble']:key.split('-');
  return families.filter(f=>!schema.catalog[f]?.length);
}
function missingMessage(missing){
  return 'No textures available for '+missing.map(f=>f==='acp'?'solid colour':f).join(' and ')+'. Add files under '+
    missing.map(f=>'products/'+(f==='acp'?'solid':f)).join(' and ')+' or choose another combination.';
}
async function submitProject(body){
  // Wake a scaled-down HTTP worker on a read-only request. Never replay a paid submission.
  $('generate').textContent='Checking worker and materials…';
  const started=Date.now();
  let schema;
  for(let attempt=0;attempt<2;attempt++){
    try{schema=await api('schema');break;}
    catch(err){
      if(attempt===0 && Date.now()-started<15000 && [0,502,503,504].includes(err.status)){
        $('generate').textContent='Waiting for a worker…';
        await new Promise(resolve=>setTimeout(resolve,1800));
        continue;
      }
      throw new Error('Worker check failed. '+err.message+' No photo was uploaded.');
    }
  }
  if(!schema?.catalog)throw new Error('Studio returned an unexpected catalogue. Check the deployment. No photo was uploaded.');
  if(schema.storage_blocked)throw new Error('Project storage unavailable. Attach the network volume and check DATA_DIR. No photo was uploaded.');
  syncCatalogue(schema);
  const selected=body.selected_skus;
  const families=selected?Object.keys(finishKeys).filter(f=>selected[finishKeys[f]]):[];
  const missing=selected?families.filter(f=>!schema.catalog[f]?.length):missingMaterials(schema,body.random_case);
  for(const f of families){
    const id=selected[finishKeys[f]];
    if(id!=='auto'&&!schema.catalog[f]?.some(r=>r.value===id))
      throw Error('The selected '+finishNames[f]+' swatch is unavailable. Reload the catalogue. No photo was uploaded.');
  }
  if(missing.length)throw new Error(missingMessage(missing)+' No photo was uploaded.');
  $('generate').textContent=schema.catalog_download_pending?'Uploading photo and preparing textures…':'Uploading your photo…';
  try{
    const project=await api('projects',body);
    if(typeof project.id!=='string'||!project.id)throw new Error('Studio did not confirm a project ID.');
    return project;
  }catch(err){
    const uncertain=!err.status||err.status>=500||err.status===408||err.status<400;
    throw new Error('Create failed. '+err.message+(uncertain?' Check saved projects before submitting again.':''));
  }
}
function showError(id, message){$(id).textContent = message || ''; $(id).hidden = !message;}
function fileURL(id, name){return `files/${encodeURIComponent(id)}/${encodeURIComponent(name)}`;}
function fillSelect(id, values, selected){
  const select=$(id); select.replaceChildren();
  for(const item of values){const option=document.createElement('option');option.value=item.value;option.textContent=item.label;select.append(option);}
  if(selected && values.some(item=>item.value===selected))select.value=selected;
}
function populateSkuSelectors(catalog){
  if(!catalog)return;
  const warning=$('catalog-warning');
  if(warning){
    const missing=['wood','acp','marble'].filter(k=>!catalog[k]?.length);
    warning.hidden=!missing.length;
    warning.textContent='No texture files available for '+missing.map(f=>finishNames[f]).join(', ')+'. Add swatches under products/<family>/ before requesting these finishes.';
  }
  const setup=(id,items,noneLabel)=>{
    const el=$(id);if(!el)return;
    el.replaceChildren();
    const autoOpt=document.createElement('option');autoOpt.value='auto';autoOpt.textContent='Auto - choose a product for me';autoOpt.defaultSelected=true;el.append(autoOpt);
    const noneOpt=document.createElement('option');noneOpt.value='none';noneOpt.textContent=noneLabel;el.append(noneOpt);
    for(const item of (items||[])){const o=document.createElement('option');o.value=item.value;o.textContent=item.label;el.append(o);}
    el.value='auto';
  };
  setup('sku-primary-wood',catalog.wood,'None · do not apply wood');
  setup('sku-primary-acp',catalog.acp,'None · do not apply Solid Colour');
  setup('sku-marble',catalog.marble,'None · do not apply marble');
  setup('regen-primary-wood',catalog.wood,'None · do not apply wood');
  setup('regen-primary-acp',catalog.acp,'None · do not apply Solid Colour');
  setup('regen-marble',catalog.marble,'None · do not apply marble');
}
function readSkuSelection(prefix){
  const pw=$(prefix+'-primary-wood')?.value || 'auto';
  const pa=$(prefix+'-primary-acp')?.value || 'auto';
  const m=$(prefix+'-marble')?.value || 'auto';
  const res={
    primary_wood: pw==='none'?null:pw,
    primary_acp: pa==='none'?null:pa,
    marble: m==='none'?null:m,
  };
  return res;
}
const CREATE_CASES = ['wood','acp','marble','wood-acp','acp-marble','wood-marble','all'];
function selectCreateCase(key){
  state.createCase=CREATE_CASES.includes(key)?key:null;
  let label='';
  for(const button of document.querySelectorAll('[data-create-case]')){
    const selected=button.dataset.createCase===state.createCase;
    button.setAttribute('aria-pressed',String(selected));
    if(selected)label=button.textContent.trim();
  }
  renderPicks();
  const missing=label?missingMaterials(state.schema,state.createCase):[];
  if(missing.length){
    $('initial-material-status').textContent=label+' — '+missingMessage(missing);
    return;
  }
  $('initial-material-status').textContent=label?`Selected: ${label}. Choose a swatch below or leave Auto.`:'Choose a combination to enable generation.';
}
function categoryChanged(){
  if(!state.schema)return;
  const kind=$('building-type').value;
  fillSelect('subtype',state.schema.subtypes[kind],kind==='residential'?'house':'general-shop');
  fillSelect('theme',state.schema.themes[kind]);
  $('name-label').textContent=kind==='commercial'?'Plain shop-name text · optional':'Entrance nameplate · optional';
  $('business-name').value='';
  $('business-name').placeholder='Leave blank for no text';
}
function updateButtons(){
  for(const button of document.querySelectorAll('[data-video-option]')){
    button.disabled=state.busy || state.submitting || !!state.project?.active;
  }
  $('generate').disabled=!state.schema || !state.file || !state.createCase || state.busy || state.submitting;
  for(const button of document.querySelectorAll('[data-create-case]'))button.disabled=state.busy || state.submitting;
  $('generate').textContent=state.submitting?'Uploading your photo…':state.busy?'A project is generating…':'Create my two designs ↗';
  $('retry').disabled=state.busy || state.submitting;
  $('refresh-designs').disabled=state.busy || state.submitting || !state.project?.can_redesign;
  if($('regenerate-materials'))$('regenerate-materials').disabled=state.busy || state.submitting || !state.project?.can_regenerate_materials;
  for(const button of document.querySelectorAll('[data-material-case]'))button.disabled=state.busy || state.submitting || !comparisonReady();
}
function setFile(file){
  showError('form-error','');
  if(!file)return;
  if(!['image/jpeg','image/png','image/webp'].includes(file.type) || file.size>12*1024*1024){
    showError('form-error','Choose a JPG, PNG or WebP file up to 12 MB.');return;
  }
  if(state.preview)URL.revokeObjectURL(state.preview);
  state.file=file;state.preview=URL.createObjectURL(file);
  $('upload-preview').src=state.preview;$('upload-preview').hidden=false;
  $('upload-placeholder').hidden=true;$('change-photo').hidden=false;
  $('file-info').textContent=`${file.name} · ${(file.size/1024/1024).toFixed(1)} MB`;
  updateButtons();
}
function readFile(file){return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=()=>reject(new Error('Unable to read this photo.'));reader.readAsDataURL(file);});}
function newProject(){
  state.current=null;state.project=null;state.selected=null;
  for(const f of Object.keys(pinned))delete pinned[f];
  $('design-form').reset();state.file=null;selectCreateCase(null);
  if(state.preview){URL.revokeObjectURL(state.preview);state.preview=null;}
  $('upload-preview').removeAttribute('src');$('upload-preview').hidden=true;
  $('upload-placeholder').hidden=false;$('change-photo').hidden=true;
  $('file-info').textContent='Keep the whole building in frame, including its roof and entrance.';
  categoryChanged();showError('form-error','');
  history.replaceState(null,'',location.pathname);
  $('create-view').hidden=false;$('project-view').hidden=true;
  for(const item of $('project-list').children)item.classList.remove('active');
  window.scrollTo({top:0,behavior:'smooth'});updateButtons();
}
function openProject(id){
  state.current=id;state.project=null;state.selected=null;
  showError('redesign-error','');
  $('material-comparison-panel').hidden=true;showError('comparison-error','');
  history.replaceState(null,'',`#${encodeURIComponent(id)}`);
  $('create-view').hidden=true;$('project-view').hidden=false;
  $('project-title').textContent='Opening your project…';$('results-section').hidden=true;$('job-error').hidden=true;
  $('progress-panel').hidden=true;$('project-badge').textContent='Loading';
  window.scrollTo({top:0,behavior:'smooth'});refresh();
}
function renderProjects(items){
  const key=JSON.stringify(items)+state.current;
  if($('project-list').dataset.key===key)return;
  $('project-list').dataset.key=key;
  $('project-list').replaceChildren();
  if(!items.length){const empty=document.createElement('p');empty.className='muted empty-projects';empty.textContent='Your designs will live here.';$('project-list').append(empty);}
  for(const item of items){
    const button=document.createElement('button');button.className=`project-link${item.id===state.current?' active':''}`;
    const title=document.createElement('span');title.textContent=item.title;
    const status=document.createElement('small');status.textContent=item.status==='running'?'Creating…':item.status==='failed'?'Needs attention':item.material_status==='review_required'?'Review required':item.images_ready?'Designs ready':'Saved project';
    button.append(title,status);button.addEventListener('click',()=>openProject(item.id));$('project-list').append(button);
  }
}
function setImage(id,url){const element=$(id);if(element.getAttribute('src')!==url)element.src=url;}
function renderBaseDesigns(project){
  if(project.has_base_design_stage===false){$('base-designs-panel').hidden=true;return;}
  const names=project.files.filter(name=>/^design_[12]\.png$/.test(name));
  $('base-designs-panel').hidden=!names.length && !project.images_ready;
  $('base-designs-empty').hidden=names.length>0 || !project.images_ready;
  const key=project.id+':'+names.join(',');
  if($('base-design-grid').dataset.key===key)return;
  $('base-design-grid').dataset.key=key;$('base-design-grid').replaceChildren();
  for(const name of names){
    const option=name.match(/[12]/)[0];
    const card=document.createElement('article');card.className='result-card';
    const image=document.createElement('img');image.src=fileURL(project.id,name);image.alt=`Elevation design ${option} before materials`;
    const info=document.createElement('div');info.className='result-info';
    const title=document.createElement('strong');title.textContent=`Design ${option}`;
    const actions=document.createElement('div');actions.className='base-design-actions';
    const view=document.createElement('a');view.href=image.src;view.target='_blank';view.rel='noopener noreferrer';view.textContent='View full image ↗';
    const save=document.createElement('a');save.href=image.src;save.download=`${project.id}-${name}`;save.textContent='↓ Save image';save.setAttribute('aria-label',`Save design ${option} image`);
    actions.append(view,save);info.append(title,actions);card.append(image,info);$('base-design-grid').append(card);
  }
}
function addAlignmentAction(actions,project,option){
  const base_hash=project.design_hashes?.[option],result_hash=project.option_hashes?.[option];
  const legacy=/possible local shift near \(/i.test(project.material_warnings?.[option]||'');
  const ready=project.alignment_options?.includes(String(option));
  if(!base_hash || !result_hash || (!ready && !legacy))return;
  const btn=document.createElement('button'),note=document.createElement('span');
  btn.type='button';
  btn.textContent=ready?'Download aligned copy':'Check alignment and download';
  btn.title='Fit a separate PNG to the base framing. The saved design and project ZIP stay unchanged.';
  note.className='field-help';note.setAttribute('role','status');
  btn.addEventListener('click',async()=>{
    if(state.busy || state.submitting){note.textContent='Wait for generation to finish.';return;}
    btn.disabled=true;note.textContent='Checking alignment...';
    try{
      const response=await fetch('api/projects/'+encodeURIComponent(project.id)+'/aligned-copy',{
        method:'POST',headers:{'Content-Type':'application/json','X-Studio-Request':'1'},
        body:JSON.stringify({option,base_hash,result_hash})
      });
      if(!response.ok || !response.headers.get('Content-Type')?.startsWith('image/png')){
        const details=await response.json().catch(()=>({}));
        throw apiFailure(response.status,responseDetail(details)||'No aligned image received.');
      }
      const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
      link.href=url;link.download=project.id+'-option_'+option+'_aligned.png';link.click();
      setTimeout(()=>URL.revokeObjectURL(url),60000);
      note.textContent='Aligned PNG ready. Check window edges and texture detail. The original is unchanged.';
    }catch(error){note.textContent=error.message;}
    finally{btn.disabled=false;}
  });
  actions.append(btn,note);
}
function videoAction(card,project,option){
  const hash=project.option_hashes?.[option];
  if(!project.images_ready || !hash || (project.active && project.operation!=='video'))return;
  const box=document.createElement('section');
  box.className='wan-video';
  const existing=project.videos?.[option];
  const note=document.createElement('p');
  note.className='field-help';
  note.setAttribute('role','status');
  if(existing?.source_sha256===hash){
    const player=document.createElement('video');
    player.src=existing.url;
    player.controls=true;
    player.preload='none';
    player.playsInline=true;
    player.poster=card.querySelector('img').src;
    player.setAttribute('aria-label','Video of Design '+option);
    const download=document.createElement('a');
    download.href=existing.url;
    download.download=project.id+'-design-'+option+'.mp4';
    download.textContent='Download video · MP4';
    note.textContent='Check window edges, lighting and finishes before sharing.';
    box.append(player,download,note);
  }else{
    const button=document.createElement('button');
    button.type='button';
    button.className='primary';
    button.dataset.videoOption=option;
    const running=project.active && project.operation==='video' && project.video_option===option;
    button.textContent=running?'Making video for Design '+option+'…':'Generate video from Design '+option;
    note.textContent='Uses this finished image. Check the finishes first. About 16 seconds · Extra GPU time.';
    button.addEventListener('click',async()=>{
      if(state.busy || state.submitting || state.project?.active || state.current!==project.id)return;
      state.submitting=true;
      updateButtons();
      note.textContent='Starting Wan for Design '+option+'…';
      try{
        const result=await api('projects/'+encodeURIComponent(project.id)+'/video',{option,source_sha256:hash});
        state.busy=result.active;
        if(state.current===project.id)renderProject(result);
      }catch(error){
        note.textContent=error.message;
      }finally{
        state.submitting=false;
        updateButtons();
        await refresh();
      }
    });
    box.append(button,note);
  }
  card.append(box);
}

function renderResults(project){
  const ver=`v=${project.revision||0}-${project.material_revision||1}`;
  const badge=$('material-stage-badge');
  if(badge){
    const ms=project.material_status;
    const labels={in_progress:'Material application in progress',completed:'Material application completed',review_required:'Material application needs review',failed:'Material application failed'};
    badge.textContent=labels[ms]||'';
    badge.hidden=!badge.textContent;
  }
  const key=project.id+':'+ver+':'+project.files.filter(name=>name.startsWith('option_')).join(',')+JSON.stringify([project.material_warnings,project.alignment_options,project.option_hashes,project.finish_checks,project.videos,project.video_option,project.active,project.images_ready,project.operation]);
  if($('result-grid').dataset.key!==key){
    $('result-grid').dataset.key=key;$('result-grid').replaceChildren();
    for(let option=1;option<=2;option++){
      if(!project.files.includes(`option_${option}.png`))continue;
      const card=document.createElement('article');card.className='result-card';card.dataset.option=option;
      const image=document.createElement('img');image.src=fileURL(project.id,`option_${option}.png`)+`?${ver}`;image.alt=`Candidate front elevation design ${option}`;
      const info=document.createElement('div');info.className='result-info';
      const label=document.createElement('strong');label.textContent=`Candidate ${option}${project.mapped_options?.includes(String(option))?' (projection)':''}`;
      const link=document.createElement('a');link.href=image.src;link.target='_blank';link.rel='noopener noreferrer';link.textContent='View full image ↗';
      const save=document.createElement('a');save.href=image.src;save.download=`${project.id}-option_${option}.png`;save.textContent='↓ Save image';save.setAttribute('aria-label',`Save candidate ${option} image`);
      const actions=document.createElement('div');actions.className='base-design-actions';actions.append(link,save);
      addAlignmentAction(actions,project,option);
      info.append(label,actions);card.append(image,info);
      const skus=project.selected_skus?.[String(option)] || [];
      if(skus.length){
        const skuList=document.createElement('p');skuList.className='field-help sku-list';
        skuList.textContent='Selected sheets · '+skus.map(s=>`${finishNames[s.family]}: ${s.name} (${s.id})`).join(' · ');
        card.append(skuList);
        const checks=project.finish_checks?.[option];
        if(checks){
          const note=document.createElement('p');note.className='field-help sku-list';
          note.textContent=skus.map(s=>{
            const family=finishNames[s.family]||s.family;
            return family+' '+(checks[s.family]?.evidence==='colour_change_only'?'(colour change only)':'(check placement)');
          }).join(' / ');
          card.append(note);
        }
      }
      $('result-grid').append(card);
      if(project.unchanged_material_options?.includes(option)){
        const note=document.createElement('p');note.className='material-pass-note';
        note.textContent='The material pass kept this design unchanged.';card.append(note);
      }
      if(project.material_warnings?.[String(option)]){
        const note=document.createElement('p');note.className='material-pass-note';note.setAttribute('role','status');
        note.textContent=project.material_warnings[String(option)];card.append(note);
      }
      videoAction(card,project,option);
    }
  }
  setImage('original-image',fileURL(project.id,'original.png'));
  if(project.files.includes('cleaned.png'))setImage('cleaned-image',fileURL(project.id,'cleaned.png'));
  $('images-download').hidden=!project.files.includes('images.zip');$('images-download').href=fileURL(project.id,'images.zip');
  renderChoice();
}
function renderChoice(){
  updateButtons();
}
function renderProject(project){
  const entering=state.project?.id!==project.id;
  state.project=project;
  const failed=['failed','interrupted'].includes(project.status);
  const blocked=!!project.blocked_designs?.length;
  $('retry').hidden=blocked;
  $('retry').textContent=project.operation==='video'?'Retry video for Design '+project.video_option:'Resume / retry';
  $('regen-settings').hidden=blocked || !project.images_ready;
  if(entering || state.regenRevision!==project.material_revision){
    state.regenRevision=project.material_revision;
    $('regen-option').value='both';
    $('regen-settings').open=false;
    $('material-comparison-panel').open=false;
    resetRegenPicks();
  }
  // Cards already display their own warnings. Keep project-level issues visible separately.
  const notes=(project.quality_warnings||[]).filter(note=>{
    const match=/^Design ([12]) - (.*)$/.exec(note);
    return !match || !project.material_warnings?.[match[1]]?.includes(match[2]);
  });
  showError('quality-notice',notes.join(' '));
  $('project-title').textContent=project.title;$('project-id').textContent=project.id;
  $('project-subtitle').textContent=project.has_base_design_stage===false
    ?'Two designs created directly from your cleaned building, theme and material samples.'
    :'Studio creates two base designs first, then applies your finishes automatically.';
  $('design-round').textContent=`Round ${project.design_round || 1} · Refresh whenever you want another pair. One round generates at a time.`;
  $('previous-designs').hidden=!project.parent_project;
  $('project-badge').textContent=project.active?'Creating…':failed?'Needs attention':project.material_status==='review_required'?'Review required':project.images_ready?'Designs ready':'Ready to resume';
  $('job-error').hidden=project.operation==='compare_materials' || !(failed || (!project.active && !project.images_ready));
  $('job-error-title').textContent=project.status==='interrupted'?'Your project is saved':'This project needs attention';
  if(failed && project.operation==='video')$('job-error-title').textContent='Video paused · Your images are still available';
  $('job-error-text').textContent=project.error || (project.operation==='video'?'Resume the video for this design.':'') || 'Resume to finish the saved designs automatically.';
  $('progress-panel').hidden=!project.active;
  $('current-stage').textContent=project.stage || 'Preparing your photo';
  $('stage-list').hidden=project.operation==='video';
  $('stage-list').replaceChildren();
  for(const [index,stage] of project.stages.entries()){
    const li=document.createElement('li');li.className=stage.status;const mark=document.createElement('i');mark.textContent=stage.status==='completed'?'✓':String(index+1);li.append(mark,document.createTextNode(stage.label));$('stage-list').append(li);
  }
  $('results-section').hidden=!(blocked || (!project.active && project.can_regenerate_materials) || project.files.some(name=>name.startsWith('option_')));
  if(blocked)$('job-error-text').textContent='Design '+project.blocked_designs.join(', ')+' failed review. Use Generate 2 new designs below. This starts a new round.';
  renderBaseDesigns(project);
  renderMaterialComparison(project);
  if(!$('results-section').hidden)renderResults(project);
  updateButtons();
}
async function refresh(){
  if(state.polling)return;state.polling=true;
  try{
    const projects=await api('projects');state.busy=!!projects.active_project;renderProjects(projects.projects);
    const current=state.current;
    if(current){
      try{
        const project=await api('projects/'+encodeURIComponent(current));
        if(state.current===current)renderProject(project);
      }catch(error){
        if(state.current!==current)return;
        if(error.status!==404 || error.code!=='project_unavailable')throw error;
        state.project=null;
        state.current=null;
        state.pollErrors=0;
        history.replaceState(null,'',location.pathname);
        $('create-view').hidden=false;
        $('project-view').hidden=true;
        showError('connection-alert',error.message+' No job was restarted.');
        updateButtons();
        return;
      }
    }
    state.pollErrors=0;showError('connection-alert','');updateButtons();
  }catch(error){
    if(error.status===401 || error.status===403){
      state.pollErrors=3;
      showError('connection-alert',error.message+' Checks paused. Reconnect to view existing work.');
      return;
    }
    state.pollErrors++;
    const action=state.pollErrors>=3?'Automatic checks paused. Reload the page to reconnect.':'Reload to reconnect.';
    showError('connection-alert',`${error.message} ${action}`);
  }
  finally{state.polling=false;}
}
async function pollActiveJob(){
  if(state.pollErrors>=3 || state.polling || state.submitting || !(state.busy || state.project?.active))return;
  await refresh();
  if(!state.pollErrors && !state.busy)await health();
}
async function health(){
  try{const value=await api('health');
    showError('storage-alert',value.storage_blocked?'Project storage unavailable. Attach your network volume and verify DATA_DIR before generating.':
      value.storage==='unverified'?'Persistent storage is unverified. A worker restart can make projects unavailable.':'');
    $('engine-status').textContent=({idle:'Studio ready. Engine starts on demand.',starting:'Starting image engine',failed:'Engine startup failed. Check the job error.',stopped:'Engine stopped. Retry to restart.'})[value.engine] || (value.online?'Image engine connected':'Image engine is offline');document.querySelector('.sidebar').classList.toggle('offline',!value.online && value.engine!=='idle' && value.engine!=='starting');}
  catch{$('engine-status').textContent='Studio disconnected';}
}
document.querySelectorAll('[name="building_type"]').forEach(input=>input.addEventListener('change',categoryChanged));
$('image-input').addEventListener('change',event=>setFile(event.target.files[0]));
$('drop-zone').addEventListener('keydown',event=>{if(event.target===$('drop-zone') && ['Enter',' '].includes(event.key)){event.preventDefault();$('image-input').click();}});
for(const type of ['dragenter','dragover'])$('drop-zone').addEventListener(type,event=>{event.preventDefault();$('drop-zone').classList.add('dragging');});
for(const type of ['dragleave','drop'])$('drop-zone').addEventListener(type,event=>{event.preventDefault();$('drop-zone').classList.remove('dragging');if(type==='drop')setFile(event.dataTransfer.files[0]);});
$('new-project').addEventListener('click',newProject);
document.querySelector('.brand').addEventListener('click',event=>{event.preventDefault();newProject();});
for(const button of document.querySelectorAll('[data-create-case]'))button.addEventListener('click',()=>{showError('form-error','');selectCreateCase(button.dataset.createCase);updateButtons();});
$('design-form').addEventListener('submit',async event=>{
  event.preventDefault();if(!state.file || !state.createCase || state.submitting || state.busy)return;
  state.submitting=true;updateButtons();showError('form-error','');
  try{
    const values=Object.fromEntries(new FormData(event.target));values.seed=Number(values.seed);
    if(!Number.isSafeInteger(values.seed) || values.seed < -1)throw new Error('Use −1 for random, or a whole-number seed.');
    const body={image:await readFile(state.file),preferences:values,...finishPayload(state.createCase)};
    const project=await submitProject(body);
    if(state.schema.catalog_download_pending)api('schema').then(syncCatalogue).catch(()=>{
      showError('connection-alert','Design saved. Refresh to reload the catalogue.');
    });
    state.busy=project.active;openProject(project.id);health();
  }catch(error){showError('form-error',error.message);}
  finally{state.submitting=false;updateButtons();}
});
$('retry').addEventListener('click',async()=>{
  state.submitting=true;updateButtons();
  try{const p=await api(`projects/${encodeURIComponent(state.current)}/resume`,{});state.busy=p.active;await refresh();}
  catch(error){$('job-error-text').textContent=error.message;}
  finally{state.submitting=false;updateButtons();}
});
$('refresh-designs').addEventListener('click',async()=>{
  if(state.busy || state.submitting || !state.project?.can_redesign)return;
  const source=state.current;
  state.submitting=true;updateButtons();showError('redesign-error','');
  try{
    const project=await api(`projects/${encodeURIComponent(source)}/redesign`,{});
    state.busy=project.active;openProject(project.id);health();
  }catch(error){showError('redesign-error',error.message);}
  finally{state.submitting=false;updateButtons();}
});
if($('regenerate-materials'))$('regenerate-materials').addEventListener('click',async()=>{
  if(state.busy || state.submitting || !state.project?.can_regenerate_materials)return;
  state.submitting=true;updateButtons();showError('redesign-error','');
  try{
    const payload={};
    const optVal=$('regen-option')?.value;
    if(optVal==='1' || optVal==='2')payload.option=Number(optVal);
    const edits=regenEdits();
    if(Object.keys(edits).length)payload.selected_skus=edits;
    const project=await api(`projects/${encodeURIComponent(state.current)}/regenerate-materials`,payload);
    state.busy=project.active;await refresh();
  }catch(error){showError('redesign-error',error.message);}
  finally{state.submitting=false;updateButtons();}
});
$('previous-designs').addEventListener('click',()=>{
  if(state.project?.parent_project)openProject(state.project.parent_project);
});
$('finish-close').onclick=()=>$('finish-dialog').close();
$('regen-option').addEventListener('change',resetRegenPicks);
$('load-swatches').onclick=async()=>{
  const button=$('load-swatches'),status=$('swatch-status');
  if(state.busy||state.submitting)return;
  button.disabled=true;state.submitting=true;updateButtons();status.textContent='Loading catalogue…';
  try{
    await api('catalog/load',{});
    syncCatalogue(await api('schema'));
    selectCreateCase(state.createCase);
    status.textContent=Object.keys(finishNames).map(f=>finishNames[f]+' '+state.schema.catalog[f].length).join(' · ');
  }catch(e){status.textContent=e.message;}
  finally{button.disabled=false;state.submitting=false;updateButtons();}
};
async function init(){
  try{syncCatalogue(await api('schema'));fillSelect('building-type',state.schema.building_types,'residential');categoryChanged();fillSelect('palette',state.schema.palettes,'auto');fillSelect('finish',state.schema.finishes,'auto');
    const id=decodeURIComponent(location.hash.slice(1));if(/^[A-Za-z0-9][A-Za-z0-9_-]{0,80}$/.test(id))openProject(id);
    await refresh();health();updateButtons();
    // Keep the active job visible. No background HTTP traffic from idle Studio tabs.
    setInterval(pollActiveJob,3000);
  }catch(error){showError('connection-alert',`Could not open the studio: ${error.message}. Refresh this page to reconnect.`);}
}
init();

function comparisonReady(){
  const p=state.project;
  return !!p && (p.material_comparison_options||[]).includes(Number($('comparison-option').value));
}
function renderMaterialComparison(p){
  const opts=p.material_comparison_options||[], batch=p.material_comparison;
  $('material-comparison-panel').hidden=!opts.length&&!batch;
  const select=$('comparison-option'), old=Number(select.value);
  const key=opts.join(',');
  if(select.dataset.key!==key){fillSelect('comparison-option',opts.map(i=>({value:String(i),label:`Design ${i}`})),String(opts.includes(old)?old:opts[0]));select.dataset.key=key;}

  const grid=$('comparison-grid'), link=$('comparison-download');
  const url=(name)=>`material-comparisons/${encodeURIComponent(p.id)}/${encodeURIComponent(batch.run_id)}/${encodeURIComponent(name)}`;
  const displayKey=JSON.stringify([p.id,batch,p.active,p.operation,p.status,p.error]);
  if(grid.dataset.key===displayKey && !(batch?.status==='running'&&!p.active))return;
  grid.dataset.key=displayKey;grid.replaceChildren();link.hidden=true;
  if(!batch){$('comparison-status').textContent=p.active&&p.operation==='compare_materials'?'Preparing comparison…':'Independent GPU generations; no additional 2511 generation.';if(p.operation==='compare_materials'&&p.error)showError('comparison-error',p.error);return;}
  const count=batch.cases.filter(c=>c.status==='complete').length;
  const status=batch.status==='running'&&!p.active?'interrupted':batch.status;
  $('comparison-status').textContent=`Design ${batch.option} · seed ${batch.seed} · ${count}/${batch.cases.length} complete · ${status}. ${batch.note||''}`;
  if(p.operation==='compare_materials' && p.error)$('material-comparison-panel').open=true;
  if(p.operation==='compare_materials'&&p.error)showError('comparison-error',p.error);
  else if(batch.error)showError('comparison-error',batch.error);
  const card=(label,file,desc)=>{const figure=document.createElement('figure');figure.className='comparison-card';const cap=document.createElement('figcaption');cap.textContent=label;figure.append(cap);if(file){const a=document.createElement('a');a.href=url(file);a.target='_blank';a.rel='noopener';const img=document.createElement('img');img.src=a.href;img.alt=label;img.loading='lazy';a.append(img);figure.append(a);const dl=document.createElement('a');dl.href=url(file);dl.download=file;dl.textContent='Download image';figure.append(dl);}const text=document.createElement('p');text.className='field-help';text.textContent=desc;figure.append(text);grid.append(figure);};
  if(batch.baseline)card('Original 2511 baseline','baseline.png','Same image used for all selected tests');
  for(const c of batch.cases){const products=c.families.map(f=>batch.products?.[f]?`${finishNames[f]}: ${batch.products[f].id}`:finishNames[f]).join(' · ');card(c.label,c.file,c.status==='complete'?`${products} · ${c.elapsed_seconds}s · ${c.diagnostics?.warning||'Visual inspection required'}`:c.status==='running'&&status==='interrupted'?'Interrupted':c.error||c.status);}
  if(batch.status==='complete'){link.href=url('comparison.zip');link.hidden=false;}
}
$('comparison-option').addEventListener('change',updateButtons);
for(const button of document.querySelectorAll('[data-material-case]'))button.addEventListener('click',async()=>{
  if(!comparisonReady()||state.busy||state.submitting)return;
  const id=state.current, seed=Number($('comparison-seed').value);
  if(!Number.isSafeInteger(seed)||seed<0){showError('comparison-error','Enter a non-negative integer seed.');return;}
  state.submitting=true;showError('comparison-error','');updateButtons();
  try{const project=await api(`projects/${encodeURIComponent(id)}/compare-materials`,{option:Number($('comparison-option').value),seed,random_case:button.dataset.materialCase});state.busy=true;if(state.current===id)renderProject(project);}
  catch(error){showError('comparison-error',error.message);}
  finally{state.submitting=false;updateButtons();refresh();}
});
