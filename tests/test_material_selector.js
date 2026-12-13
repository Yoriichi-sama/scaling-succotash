'use strict';
// Exercise the shipped browser functions with a minimal DOM (no network or GPU).
const fs=require('fs');
const vm=require('vm');
const assert=require('assert/strict');
class Element {
  constructor(){this.children=[];this.value='';this.defaultSelected=false;}
  replaceChildren(){this.children=[];}
  append(child){this.children.push(child);}
  reset(){this.value=this.children.find(o=>o.defaultSelected)?.value||this.children[0]?.value||'';}
}
const elements={};
for(const prefix of ['sku','regen'])for(const key of ['primary-wood','primary-acp','marble'])elements[`${prefix}-${key}`]=new Element();
const document={getElementById:id=>elements[id],createElement:()=>new Element()};
const source=fs.readFileSync(require('path').join(__dirname,'../web/app.js'),'utf8');
const context=vm.createContext({document});
vm.runInContext(source.slice(0,source.indexOf('function categoryChanged')),context);
context.populateSkuSelectors({wood:[{value:'W1',label:'Wood 1'}],acp:[{value:'A1',label:'ACP 1'}],marble:[{value:'M1',label:'Marble 1'}]});
const read=prefix=>JSON.parse(JSON.stringify(context.readSkuSelection(prefix)));
assert.deepEqual(read('sku'),{primary_wood:'auto',primary_acp:'auto',marble:'auto'});
assert.deepEqual(read('regen'),read('sku'));
elements['sku-primary-acp'].value='A1';elements['sku-marble'].value='none';
assert.deepEqual(read('sku'),{primary_wood:'auto',primary_acp:'A1',marble:null});
for(const item of Object.values(elements))item.value='none';
assert.deepEqual(read('sku'),{primary_wood:null,primary_acp:null,marble:null});
for(const item of Object.values(elements))item.reset();
assert.deepEqual(read('sku'),{primary_wood:'auto',primary_acp:'auto',marble:'auto'});
console.log('Selector checks passed: defaults, mixed choice, all None, and form reset.');
// New-project combinations are independent of the saved-project SKU controls.
const createButtons=['wood','acp','marble','wood-acp','acp-marble','wood-marble','all'].map(key=>({dataset:{createCase:key},textContent:key,attrs:{},setAttribute(k,v){this.attrs[k]=v;}}));
elements['initial-material-status']=new Element();
document.querySelectorAll=()=>createButtons;
for(const button of createButtons){
  context.selectCreateCase(button.dataset.createCase);
  assert.equal(button.attrs['aria-pressed'],'true');
  assert.equal(createButtons.filter(b=>b.attrs['aria-pressed']==='true').length,1);
  assert.ok(elements['initial-material-status'].textContent.includes(button.dataset.createCase));
}
context.selectCreateCase(null);
assert.equal(createButtons.filter(b=>b.attrs['aria-pressed']==='true').length,0);
console.log('Seven initial combination buttons: selection, exclusivity and reset passed.');

// No placement step. Check saved siblings with different products, exclusions, and retry.
for(const id of ['retry','regen-settings','regen-option','material-comparison-panel','regenerate-materials',
 'project-title','project-id','project-subtitle','design-round','previous-designs','project-badge','job-error',
 'job-error-title','job-error-text','progress-panel','current-stage','results-section','stage-list']){
  elements[id]=new Element();
}
context.showError=()=>{};
context.renderResults=context.renderBaseDesigns=context.renderMaterialComparison=context.updateButtons=()=>{};
vm.runInContext(source.slice(source.indexOf('function renderProject(project)'),source.indexOf('async function refresh()')),context);
const legacy={id:'old',active:false,can_regenerate_materials:true,status:'interrupted',files:[],stages:[],
 selected_skus:{1:[{family:'marble',id:'M1'}],2:[{family:'acp',id:'A1'}]},material_revision:1};
context.renderProject(legacy);
assert.equal(elements.retry.hidden,false);
assert.equal(elements['job-error'].hidden,false);
assert.equal(elements['regen-settings'].hidden,true);
assert.equal(elements['results-section'].hidden,false);
const finished={...legacy,status:'complete',images_ready:true,files:['option_1.png','option_2.png','images.zip']};
context.renderProject(finished);
assert.equal(elements['regen-settings'].hidden,false);
assert.equal(elements['regen-settings'].open,false);
assert.equal(elements['job-error'].hidden,true);
assert.equal(context.savedFinish('wood'),null);
assert.equal(context.savedFinish('marble'),undefined);
elements['regen-option'].value='1';
assert.equal(context.savedFinish('marble'),'M1');
assert.deepEqual(Object.keys(context.regenEdits()),[]);
elements['regen-primary-wood'].selectedIndex=2;
elements['regen-primary-wood'].value='W1';
assert.equal(context.regenEdits().primary_wood,'W1');
assert.deepEqual(Object.keys(context.regenEdits()),['primary_wood']);
context.renderProject(finished);
assert.equal(context.regenEdits().primary_wood,'W1');
context.renderProject({...finished,material_revision:2});
assert.deepEqual(Object.keys(context.regenEdits()),[]);
assert.doesNotMatch(source,/guided|surfacePlan|map-board|Apply marked sheets/);
console.log('PASS automatic delivery, saved selections and project transitions');
