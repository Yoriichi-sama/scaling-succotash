'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = fs.readFileSync(require('node:path').join(__dirname, '../web/app.js'), 'utf8');
const state = {busy:false, pollErrors:0, current:null};
let calls = 0, checks = 0, fail = false, active = true, message = '';
const context = vm.createContext({
  state, renderProjects(){}, updateButtons(){}, showError(id, msg){message = msg;},
  async health(){checks++},
  async api(path){
    assert.equal(path, 'projects');
    calls++;
    if(fail)throw new Error('Worker unavailable');
    return {projects:[],active_project:active?'one':null};
  }
});
vm.runInContext(source.slice(source.indexOf('async function refresh()'),source.indexOf('async function health()')),context);
async function tick(count){
  for(let i=0;i<count;i++)await context.pollActiveJob();
}
(async()=>{
  assert.doesNotMatch(source,/setInterval\(\s*(?:refresh|health)\s*,/);
  await tick(100);
  assert.equal(calls,0);
  assert.equal(checks,0);
  state.busy=true;
  await tick(2);
  active=false;
  await tick(100);
  assert.equal(calls,3);
  assert.equal(checks,1);
  state.busy=true;fail=true;
  await tick(100);
  assert.equal(calls,6,'stop after three failed status checks');
  assert.match(message,/reload/i);
  fail=false;
  await context.refresh();
  assert.equal(state.pollErrors,0);
  assert.equal(state.busy,false);
  console.log('PASS idle, active, completion, bounded failure and reconnect');
})().catch(error=>{console.error(error);process.exitCode=1;});
