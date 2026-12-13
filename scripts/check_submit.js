'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(require('path').join(__dirname,'../web/app.js'),'utf8');
const requests=[],queue=[];
const elements={};
const context=vm.createContext({
  document:{getElementById:id=>elements[id]??={}},
  setTimeout(fn){fn();},
  async fetch(url,options){
    requests.push([url, options.method||'GET']);
    const value=queue.shift();
    if(!value)throw Error('unexpected request');
    if(value instanceof Error)throw value;
    return value;
  },
});
vm.runInContext(source.slice(0,source.indexOf('function categoryChanged')),context);
const api=vm.runInContext('api',context);
const response=(status,obj,trace='')=>({status,ok:status>=200&&status<300,headers:{get:key=>key.toLowerCase()==='x-studio-request-id'?trace:null},
  text:async()=>typeof obj==='string'?obj:JSON.stringify(obj),json:async()=>obj});
const available={catalog:{wood:[{}],marble:[{}],acp:[]},catalog_download_pending:false};
const photo={image:'encoded',preferences:{seed:-1},random_case:'wood-marble'};
async function check(){
  for(const [status,data,pattern] of [
    [503,{message:'No workers available'},/503.*No workers available/i],
    [403,{detail:'Forbidden'},/403.*Forbidden/],
    [429,{},/429.*limit/i],
    [502,'<html>private body</html>',/502.*gateway/i],
    [413,'',/413.*large/i],
    [400,{error:'No valid marble catalog texture available.'},/400.*No valid marble.*aabb1234/],
    [200,'<html>sign in</html>',/200.*JSON/i]
  ]){
    queue.push(response(status,data,'aabb1234'));
    await assert.rejects(api('projects',photo),err=>pattern.test(err.message)&&!err.message.includes('<html>'));
  }
  console.log('PASS HTTP errors including the old generic fallback');
  const submit=vm.runInContext('submitProject',context);
  const reset=()=>{requests.length=0;queue.length=0;};
  reset();
  queue.push(response(200,{...available,catalog:{wood:[{}],marble:[]}}));
  await assert.rejects(submit(photo),/marble.*products\/marble/i);
  assert.deepEqual(requests,[['api/schema','GET']]);
  reset();
  queue.push(response(503,{message:'No workers available'}),response(200,available),response(201,{id:'p'}));
  assert.equal((await submit(photo)).id,'p');
  assert.deepEqual(requests.map(r=>r[1]),['GET','GET','POST']);
  reset();
  queue.push(response(200,{catalog:{},catalog_download_pending:true}),response(201,{id:'fetched'}));
  assert.equal((await submit(photo)).id,'fetched');
  reset();
  queue.push(response(200,available),response(504,{message:'timed out'}));
  await assert.rejects(submit(photo),/504.*saved projects/i);
  assert.deepEqual(requests.map(r=>r[1]),['GET','POST']);
  reset();
  queue.push(response(200,available),new Error('Network failure'));
  await assert.rejects(submit(photo),/saved projects/i);
  assert.equal(requests.length,2);
  reset();
  queue.push(response(403,{}));
  await assert.rejects(submit(photo),/403.*access/i);
  assert.equal(requests.length,1);
  reset();
  queue.push(response(503,{}),response(503,{}));
  await assert.rejects(submit(photo),/503.*no photo/i);
  assert.deepEqual(requests.map(r=>r[1]),['GET','GET']);
  reset();
  queue.push(response(200,available),response(200,{message:'other service'}));
  await assert.rejects(submit(photo),/saved projects/i);
  assert.equal(requests.length,2);
  reset();
  queue.push(response(200,{...available,storage_blocked:true}));
  await assert.rejects(submit(photo),/volume/i);
  assert.deepEqual(requests.map(r=>r[1]),['GET']);
  console.log('PASS missing material, cold start, pending catalogue, denied access and single upload');
}
check().catch(error=>{console.error(error);process.exitCode=1;});
