'use strict';
const vm=require('vm'),fs=require('fs'),assert=require('assert/strict');
const source=fs.readFileSync(require('path').join(__dirname,'../web/app.js'),'utf8');
let fetched,clicked='',fail=false;
const ctx=vm.createContext({
  document:{createElement:()=>({setAttribute(){},addEventListener(k,f){this[k]=f;},click(){clicked=this.download;}})},
  state:{busy:false,submitting:false},URL:{createObjectURL:()=>'blob:test',revokeObjectURL(){}},
  setTimeout:fn=>fn(),responseDetail:r=>r.error,apiFailure:(code,msg)=>new Error(msg),
  fetch:async(path,req)=>{
    fetched={path,req};
    return {ok:!fail,headers:{get:()=>'image/png'},blob:async()=>({}),json:async()=>({error:'Reload this project.'})};
  }
});
vm.runInContext(source.slice(source.indexOf('function addAlignmentAction'),source.indexOf('function renderResults')),ctx);
function show(project){
  let nodes=[];
  ctx.addAlignmentAction({append(...args){nodes=args;}},project,1);
  return nodes;
}
(async()=>{
  const project={id:'abc',design_hashes:{1:'design'},option_hashes:{1:'result'}};
  assert.equal(show(project).length,0);
  const [old]=show({...project,material_warnings:{1:'option_1: possible local shift near (81%, 33%). Check structural edges.'}});
  assert.match(old.textContent,/Check alignment/);
  const [button,note]=show({...project,alignment_options:['1']});
  await button.click();
  assert.equal(fetched.path,'api/projects/abc/aligned-copy');
  assert.deepEqual(JSON.parse(fetched.req.body),{option:1,base_hash:'design',result_hash:'result'});
  assert.equal(clicked,'abc-option_1_aligned.png');
  fail=true;clicked='';await button.click();
  assert.equal(clicked,'');assert.match(note.textContent,/Reload/);assert.equal(button.disabled,false);
  console.log('PASS alignment visibility, legacy warning, download binding and error handling');
})().catch(e=>{console.error(e);process.exitCode=1;});
