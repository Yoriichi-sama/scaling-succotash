'use strict';
const vm=require('node:vm'),fs=require('node:fs'),assert=require('node:assert/strict');
const text=fs.readFileSync(require('node:path').join(__dirname,'../web/app.js'),'utf8');
const state={busy:true,current:'old-project',project:{active:true},pollErrors:0};
const elements={};
let err='',historyChanges=0;
const calls=[];
const ctx=vm.createContext({
  state,renderProjects(){},updateButtons(){},showError(id,msg){err=msg;},
  $(id){return elements[id]??={}},history:{replaceState(){historyChanges++}},location:{pathname:'/local/'},
  async health(){},
  async api(path){
    calls.push(path);
    if(path==='projects')return {projects:[],active_project:null};
    throw Object.assign(Error('Missing project'),{status:404,code:'project_unavailable'});
  }
});
vm.runInContext(text.slice(text.indexOf('async function refresh()'),text.indexOf('async function health()')),ctx);
(async()=>{
  await ctx.refresh();
  assert.equal(state.current,null);
  assert.equal(state.project,null);
  assert.equal(historyChanges,1);
  assert.match(err,/Missing project/);
  for(let i=0;i<20;i++)await ctx.pollActiveJob();
  assert.deepEqual(calls,['projects','projects/old-project']);
  state.busy=true;
  ctx.api=async path=>{calls.push(path);throw Object.assign(Error('Unauthorized'),{status:401});};
  for(let i=0;i<20;i++)await ctx.pollActiveJob();
  assert.equal(calls.length,3);
  assert.match(err,/Unauthorized/);
  console.log('PASS stale project 404 recovery and 401 polling stop');
})().catch(e=>{console.error(e);process.exitCode=1;});
