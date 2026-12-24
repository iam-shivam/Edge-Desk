'use strict'
// Exercise browser-side session handling without a network, passwords or browser storage.
const fs=require('node:fs')
const vm=require('node:vm')
const assert=require('node:assert/strict')
const source=fs.readFileSync(__dirname+'/../../frontend/js/access.js','utf8')+'\nglobalThis.testDesk=accessDesk'
const origin='http://127.0.0.1:8787'
function page({team=true,offline=false,role='admin'}={}){
 const actor={username:'demo_user',id:5,role,session_id:'test-session'}
 const state={actor,access:true,refreshes:0,calls:[],reloads:0}
 const reply=(body,status=200)=>Response.json(body,{status})
 async function transport(input,init){
  const req=new Request(typeof input==='string'?new URL(input,origin):input,init)
  const path=new URL(req.url).pathname
  const header=k=>req.headers.get(k)
  state.calls.push({path,session:header('X-Edge-Session'),csrf:header('X-Edge-CSRF'),
   key:header('Idempotency-Key'),body:await req.text()})
  if(path==='/api/v1/auth/session')return reply({csrf:'nonce',user:state.access?state.actor:null,refresh_available:true})
  if(path==='/api/v1/auth/refresh'){
   state.refreshes++
   await new Promise(resolve=>setImmediate(resolve))
   if(state.revoked)return reply({},401)
   state.access=true
   return reply({csrf:'nonce',user:state.actor})
  }
  if(path==='/api/denied')return reply({},403)
  if(path==='/api/other')return reply({})
  return reply({},state.access&&header('X-Edge-Session')===state.actor.session_id?200:401)
 }
 const body={dataset:{team:String(team)},removeAttribute(){delete this.dataset.ready}}
 const window={fetch:transport,addEventListener(){},SNAPSHOT:offline?{}:undefined}
 const context={ops:{},window,navigator:{},location:{origin,href:origin+'/',reload(){state.reloads++}},
  document:{body},Request,URL,$:()=>({replaceChildren(){}})}
 vm.runInNewContext(source,context,{filename:'access.js'})
 return {desk:context.testDesk,state,window}
}
async function main(){
 for(const mode of [{team:false},{offline:true}]){
  const {desk,state,window}=page(mode),raw=window.fetch
  assert.equal(await desk.init(),true)
  assert.equal(window.fetch,raw)
  assert.equal(state.calls.length,0)
  assert.equal(desk.can('trade'),true)
  assert.equal(desk.can('users'),false)
 }
 for(const [role,expected] of Object.entries({
  admin:'trade halt resume risk research settle audit approve users history book',
  risk:'halt resume risk research settle audit approve book',trader:'trade halt research settle book',
  analyst:'research',auditor:'history book'
 })){
  const {desk}=page({role})
  await desk.init()
  const keys='trade halt resume risk research settle audit approve users history book'.split(' ')
  assert.equal(keys.filter(desk.can).join(' '),expected)
 }
 {
  const {desk,state,window}=page()
  await desk.init()
  state.access=false
  const calls=await Promise.all([window.fetch(origin+'/api/orders',{method:'POST',
   headers:{'Idempotency-Key':'same-key'},body:'{"qty":3}'}),window.fetch(origin+'/api/state')])
  assert(calls.every(r=>r.ok))
  assert.equal(state.refreshes,1)
  const attempts=state.calls.filter(x=>x.path==='/api/orders')
  assert.equal(attempts.length,2)
  assert.deepEqual(attempts[0],attempts[1])
  assert.equal(attempts[0].csrf,'nonce')
  assert.equal(attempts[0].session,'test-session')
  assert.equal(attempts[0].key,'same-key')
  assert.equal(attempts[0].body,'{"qty":3}')
  assert.equal((await window.fetch(origin+'/api/denied')).status,403)
  assert.equal(state.refreshes,1)
  await window.fetch('https://example.invalid/api/other',{method:'POST'})
  assert.equal(state.calls.at(-1).session,null)
  assert.equal(state.calls.at(-1).csrf,null)
 }
 for(const revoked of [true,false]){
  const {desk,state,window}=page()
  await desk.init()
  if(revoked){state.access=false;state.revoked=true}
  else state.actor={...state.actor,session_id:'other-user'}
  const reply=await window.fetch(origin+'/api/orders',{method:'POST',body:'{}'})
  assert.equal(reply.status,401)
  assert.equal(state.calls.filter(c=>c.path==='/api/orders').length,1)
  assert.equal(state.reloads,1)
  assert.equal(desk.user(),null)
 }
 console.log('Access desk passed')
}
main().catch(error=>{console.error(error);process.exitCode=1})
