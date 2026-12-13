'use strict';
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const source=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
class Element {
  constructor(){this.children=[]; this.value='';this.attrs={};}
  append(...kids){this.children.push(...kids);}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this.attrs[k]=v;}
  addEventListener(k,fn){this[k]=fn;}
  showModal(){this.open=true;}
  close(){this.open=false;}
  focus(){}
}
const elements={};
const get=id=>elements[id]??=new Element();
const document={getElementById:get,createElement:()=>new Element(),querySelectorAll:()=>[]};
const c=vm.createContext({document});
const run=s=>vm.runInContext(s,c);
run(source.slice(0,source.indexOf('function categoryChanged')));
const catalog={};
for(const f of ['wood','acp','marble']){
  catalog[f]=['1','2'].map(i=>({value:f+i,label:f+' SKU '+i,previews:['small.webp','second.webp']}));
}
c.syncCatalogue({catalog});
c.selectCreateCase('all');
const picks=get('finish-picks');
assert.equal(picks.children.length,3);
for(const f of ['wood','acp','marble']){
  c.openFinishes(f,false,'auto');
  const search=get('finish-search');
  search.value='SKU 2';search.oninput();
  const cards=get('swatch-grid').children;
  assert.equal(cards.length,1);
  assert.equal(cards[0].children[0].children.length,2);
  assert.ok(cards[0].children[0].children.every(img=>img.loading==='lazy'));
  cards[0].onclick();
  assert.equal(get('finish-dialog').open,false);
}
const body=k=>JSON.parse(JSON.stringify(c.finishPayload(k)));
assert.deepEqual(body('all'),{selected_skus:{primary_wood:'wood2',primary_acp:'acp2',marble:'marble2'}});
assert.deepEqual(body('wood-marble'),{selected_skus:{primary_wood:'wood2',primary_acp:null,marble:'marble2'}});
c.openFinishes('acp',false,'acp2');get('swatch-grid').children[0].onclick();
assert.equal(body('all').selected_skus.primary_acp,'auto');
assert.deepEqual(body('acp'),{random_case:'acp'});
c.openFinishes('wood',true,'auto');get('swatch-grid').children[2].onclick();
assert.equal(c.readSkuSelection('regen').primary_wood,'wood1');
assert.equal(body('all').selected_skus.primary_wood,'wood2');
assert.ok(picks.children.some(el=>el.children[1].children[0].textContent==='Solid Colour'));
console.log("PASS searchable visual picker, two previews, Auto, exact IDs, excluded finishes and independent reapplication");
