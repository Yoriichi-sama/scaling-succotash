"use strict";
const vm=require("vm"), fs=require("fs"), assert=require("assert/strict");
const src=fs.readFileSync(require("path").join(__dirname,"../web/app.js"),"utf8");
const messages=[];
const project={id:"test",images_ready:true,option_hashes:{1:"first",2:"second"}};
function element(tag){
  return {tag,dataset:{},children:[],append(...items){this.children.push(...items)},
          addEventListener(k,f){this[k]=f;},setAttribute(k,v){this[k]=v},
          querySelector(){return {src:"design.png"}}};
}
const ctx=vm.createContext({
  document:{createElement:element},state:{current:"test",project},
  api:async (path,body)=>{messages.push({path,body});return {...project,active:true}},
  updateButtons(){},renderProject(){},refresh:async()=>{}
});
vm.runInContext(src.slice(src.indexOf("function videoAction"),src.indexOf("function renderResults")),ctx);
function render(p,i){const card=element("article");ctx.videoAction(card,p,i);return card.children[0]?.children;}
(async()=>{
  assert.equal(render({...project,images_ready:false},1),undefined);
  const [one]=render(project,1),[two]=render(project,2);
  assert.equal(messages.length,0);
  assert.match(one.textContent,/Design 1/);
  assert.match(two.textContent,/Design 2/);
  await Promise.all([two.click(),two.click()]);
  assert.equal(messages.length,1);
  assert.equal(messages[0].path,"projects/test/video");
  assert.deepEqual({...messages[0].body},{option:2,source_sha256:"second"});
  const ready={...project,videos:{2:{url:"clip.mp4",source_sha256:"second"}}};
  assert.equal(render(ready,1)[0].tag,"button");
  const [player,download]=render(ready,2);
  assert.equal(player.preload,"none");
  assert.ok(player.controls && !player.autoplay);
  assert.equal(player.src,download.href);
  assert.equal(render({...ready,option_hashes:{2:"changed"}},2)[0].tag,"button");
  console.log("PASS final-only picker, no autoplay, single submission, source binding and MP4 link");
})().catch(e=>{console.error(e);process.exitCode=1});
