'use strict'
// Exercise permission boundaries, one-time display and account routing without a live server.
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm')
const src=fs.readFileSync(__dirname+'/../../frontend/js/platform.js','utf8')+'\nglobalThis.bar=platformDesk.header();platformDesk.start()'
const tick=()=>new Promise(r=>setImmediate(r))
const fakeSecret='one-time-test-value'
const limits={credential_rpm:100,account_rpm:1500,daily_jobs:50,active_jobs:5}
function mount(tab,{admin=true,team=true,live=true,other=false,url='/w/lotus/main/'}={}){
 const events={},w={},doc={},inputs={},timers=new Set(),calls=[],posts=[],errors=[],links=[],copies=[]
 const account={org:'home',account:'main',org_name:'Home',name:'Primary',enabled:true,url:'/'}
 const alt={...account,org:'lotus',name:'<svg>',url}
 const metadata={id:3,status:'active',username:'maya',owner_id:9,label:'<script>',hint:'4567',scopes:['market'],
  can_rotate:!other,can_revoke:!other||admin}
 const data={
  28:{csrf:'c',can_manage:true,current:account,organizations:[account,alt].map(x=>({org:x.org,name:x.org,enabled:true,accounts:[x]}))},
  29:{default_days:7,max_days:30,available:{market:'Market snapshot'},keys:[metadata]},
  30:{limits,version:2,can_edit:true,requests:{account:100,credential:75},daily:{used:4,day:'2025-02-14'},active:{used:7},
   history:[{version:2,reason:'<script>',before:limits,after:{...limits,daily_jobs:10}}]}
 }[tab]
 const root={isConnected:true,innerHTML:'',dataset:{},classList:{add(){}},querySelector(){return null},
   addEventListener:(k,fn)=>events[k]=fn}
 const $=id=>id.startsWith('ops-')?root:(inputs[id]??={innerHTML:'',focus(){},querySelector(){return this},
  replaceChildren(){this.innerHTML=''},scrollIntoView(){}})
 const esc=s=>String(s).replaceAll('<','&lt;').replaceAll('>','&gt;')
 const ops={live:()=>live,badge:esc,actions:s=>s,nav:(_,s)=>s,opt:(_,s)=>esc(s),input:k=>k,
  request:async(path,body,csrf)=>{calls.push({path,body,csrf});return data},warn:(el,e)=>errors.push(e.message)}
 class Fields{
  constructor(form){this.items=form.fields}
  get(name){return this.items[name]}
  getAll(name){return this.get(name)||[]}
  delete(name){delete this.items[name]}
  [Symbol.iterator](){return Object.entries(this.items)[Symbol.iterator]()}
 }
 const listen=target=>({addEventListener:(name,fn)=>target[name]=fn,removeEventListener:name=>delete target[name]})
 const context={tab,ops,document:{...listen(doc),body:{dataset:{org:'home',account:'main'}}},window:listen(w),
  setTimeout:(fn,delay)=>{assert.equal(delay,60000);timers.add(fn);return fn},clearTimeout:fn=>timers.delete(fn),
  FormData:Fields,location:{assign:path=>links.push(path)},navigator:{clipboard:{writeText:t=>copies.push(t)}},
  accessDesk:{team:()=>team,user:()=>({id:9}),can:()=>admin,csrf:()=>'c'},
  fetch:async(path,init)=>{
   posts.push({path,init})
   return {ok:true,json:async()=>tab===28?data:{key:{...metadata,id:7,label:'Notebook'},token:fakeSecret}}
  },
  $,esc,n:v=>v==null?'—':String(v),notice:s=>s,box:(k,v)=>k+v,table:(k,v)=>v.flat().join(' ')}
 vm.runInNewContext(src,context,{filename:'platform.js'})
 async function click(pf,id=''){
  events.click({target:{closest:()=>({dataset:{pf,id}})},stopPropagation(){}})
  await tick()
 }
 async function submit(id,fields){
  const form={id,fields,elements:{password:{value:fields.password||''}}}
  events.submit({target:form,preventDefault(){}})
  await tick()
  return form
 }
 return {root,click,submit,calls,posts,errors,links,copies,$,doc,w,timers,context}
}
async function childRequests(){
 const origin='http://127.0.0.1:8787',prefix='/w/lotus/main'
 const user={id:5,username:'member',role:'risk',session_id:'sample'}
 let expired=false
 const seen=[]
 async function transport(input,init){
  const req=new Request(typeof input==='string'?new URL(input,origin):input,init)
  const url=new URL(req.url),path=url.pathname
  seen.push({path,search:url.search,session:req.headers.get('X-Edge-Session'),key:req.headers.get('Idempotency-Key'),
   body:await req.text(),csrf:req.headers.get('X-Edge-CSRF')})
  if(path===prefix+'/api/v1/auth/session')return Response.json({csrf:'nonce',user:expired?null:user,refresh_available:true})
  if(path===prefix+'/api/v1/auth/refresh'){expired=false;return Response.json({csrf:'nonce',user})}
  return Response.json({},{status:expired?401:200})
 }
 const window={fetch:transport,addEventListener(){}}
 const context={ops:{},window,document:{body:{dataset:{prefix,team:'true'}}},navigator:{},URL,Request,
  location:{origin,href:origin+prefix+'/'}}
 vm.runInNewContext(fs.readFileSync(__dirname+'/../../frontend/js/access.js','utf8')+'\nglobalThis.desk=accessDesk',context)
 assert.equal(await context.desk.init(),true)
 assert.equal(seen[0].path,prefix+'/api/v1/auth/session')
 await window.fetch('/api/state?refresh=true')
 assert.equal(seen.at(-1).path,prefix+'/api/state')
 assert.equal(seen.at(-1).search,'?refresh=true')
 await window.fetch(prefix+'/api/v1/keys')
 assert.equal(seen.at(-1).path,prefix+'/api/v1/keys')
 expired=true
 const post=new Request(origin+'/api/v1/paper/order',{method:'POST',body:'{"qty":3}',headers:{'Idempotency-Key':'once'}})
 assert((await window.fetch(post)).ok)
 assert(seen.some(c=>c.path===prefix+'/api/v1/auth/refresh'))
 const sent=seen.filter(x=>x.path===prefix+'/api/v1/paper/order')
 assert.equal(sent.length,2)
 assert.deepEqual(sent[0],sent[1])
 assert.equal(sent[0].key,'once')
 assert.equal(sent[0].session,'sample')
 assert.equal(sent[0].csrf,'nonce')
 assert.equal(sent[0].body,'{"qty":3}')
 assert(seen.every(x=>x.path.startsWith(prefix+'/')))
 await window.fetch(origin+'/w/another/main/api/state')
 assert.equal(seen.at(-1).session,null)
}
async function main(){
 await childRequests()
 for(const page of [28,29,30]){
  for(const mode of [{live:false},{team:false}]){
   const p=mount(page,mode)
   await tick()
   assert.deepEqual(p.errors,[])
   assert.equal(p.context.bar,'')
   assert.equal(p.calls.length+p.posts.length,0)
   assert.match(p.root.innerHTML,/Read-only fictional/)
   assert.doesNotMatch(p.root.innerHTML,/<form|undefined|NaN/)
  }
 }
 {
  const p=mount(28)
  await tick()
  assert.match(p.context.bar,/data-tab="28"/)
  assert.doesNotMatch(p.root.innerHTML,/<svg>/)
  await p.click('open','lotus/main')
  assert.deepEqual(p.links,['/w/lotus/main/#workspaces'])
  await p.submit('pf-switch',{org:'//external',account:'main'})
  assert.equal(p.links.length,1)
  await p.click('account-status','home/main')
  await p.click('confirm')
  assert.equal(p.calls.length,1)
  await p.click('org-status','lotus')
  assert.equal(p.calls.length,1)
  await p.click('confirm')
  assert.equal(p.calls[1].body.org,'lotus')
  assert.equal(p.calls[1].body.enabled,false)
  const form=await p.submit('pf-create-org',{org:'research',name:'Research',username:'staff',password:'new-user-input'})
  assert.equal(p.posts.length,1)
  assert.equal(p.posts[0].init.headers['X-Edge-CSRF'],'c')
  assert.equal(form.elements.password.value,'')
  assert(!JSON.stringify(p.calls).includes('new-user-input'))
 }
 {
  const p=mount(28,{url:'https://example.invalid/'})
  await tick()
  await p.click('open','lotus/main')
  assert.equal(p.links.length,0)
  assert.equal(p.errors.length,1)
 }
 for(const page of [28,30]){
  const p=mount(page,{admin:false})
  await tick()
  assert.doesNotMatch(p.root.innerHTML,/id="pf-create-|id="pf-limits"|<script>/)
  await p.click('org-status','lotus')
  await p.click('confirm')
  assert.equal(p.calls.length,1)
 }
 {
  const p=mount(29,{admin:false,other:true})
  await tick()
  assert.doesNotMatch(p.root.innerHTML,/data-pf="rotate"|data-pf="revoke"|<script>/)
  await p.click('rotate','3')
  await p.click('confirm')
  assert.equal(p.posts.length,0)
 }
 for(const close of ['dismiss','tab','timeout','pagehide']){
  const p=mount(29)
  await tick()
  await p.submit('pf-key',{label:'Notebook',expires_days:'7',scopes:['market']})
  assert.deepEqual(p.errors,[])
  assert.equal(p.$('pf-secret').value,fakeSecret)
  assert(!p.root.innerHTML.includes(fakeSecret)&&!JSON.stringify(p.calls).includes(fakeSecret))
  assert.equal(p.copies.length,0)
  await p.click('copy')
  assert.deepEqual(p.copies,[fakeSecret])
  if(close==='tab')p.doc.click({target:{closest:()=>true}})
  else if(close==='pagehide')p.w.pagehide()
  else if(close==='timeout')[...p.timers][0]()
  else await p.click('dismiss')
  assert.equal(p.$('pf-secret').value,'')
  assert.equal(p.timers.size,0)
  assert.equal(p.doc.click,undefined)
 }
 for(const option of ['rotate','revoke']){
  const p=mount(29)
  await tick()
  await p.click(option,'3')
  await p.click('cancel')
  await p.click('confirm')
  assert.equal(p.posts.length,0)
  await p.click(option,'3')
  await p.click('confirm')
  assert.equal(p.posts.length,1)
  assert.equal(p.posts[0].path,'/api/v1/keys/3/'+option)
 }
 {
  const p=mount(30)
  await tick()
  assert.doesNotMatch(p.root.innerHTML,/<script>/)
  await p.submit('pf-limits',{...limits,daily_jobs:'67',reason:'Capacity test'})
  assert.equal(p.calls.length,1)
  await p.click('confirm')
  assert.equal(p.calls[1].path,'/api/v1/usage/limits')
  assert.equal(p.calls[1].body.version,2)
  assert.equal(p.calls[1].body.limits.daily_jobs,67)
 }
 console.log('Workspace, API key and usage checks passed')
}
main().catch(e=>{console.error(e);process.exitCode=1})
