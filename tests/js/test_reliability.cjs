'use strict'
// No network, cookies, database, test server or browser dependencies.
const assert=require('node:assert/strict')
const fs=require('node:fs'),vm=require('node:vm')
const bundled=fs.readFileSync(__dirname+'/../../Sample.html','utf8').replace(/\r\n/g,'\n')
const monitorScript=fs.readFileSync(__dirname+'/../../frontend/js/reliability.js','utf8').replace(/\r\n/g,'\n').trim()
assert.ok(bundled.includes(monitorScript),'Refresh Sample.html to include the current monitoring dashboard')
const source=['benchmark','reliability'].map(file=>fs.readFileSync(__dirname+'/../../frontend/js/'+file+'.js','utf8')).join('\n')+'\nreliabilityDesk.start()'
const flush=()=>new Promise(resolve=>setImmediate(resolve))
const id='a'.repeat(32),trace='b'.repeat(32),base='/api/v1/ops'
function fixture(tab,{status='dead',paper=true,monitor=true,recover=true}={}){
 const calls=[],handlers={},errors=[],elements={},timers=new Set()
 const el={dataset:{},classList:{add(){}},isConnected:true,innerHTML:'',
  addEventListener(name,fn){handlers[name]=fn},contains(x){return !!x},
  hasAttribute(key){return key in this},setAttribute(k,v){this[k]=v},removeAttribute(k){delete this[k]},
  scrollIntoView(){},querySelector(q){return elements[q.slice(1)]}}
 const $=key=>key.startsWith('ops-')?el:(elements[key]??={innerHTML:'',scrollIntoView(){},replaceChildren(){this.innerHTML=''}})
 const doc={hidden:false,activeElement:null}
 const event={event_id:id,sequence:17,trace_id:trace,status,kind:'paper.order',actor:'<img onerror>',
  payload:{accepted:false,book:'paper',symbol:'<svg>',cash_delta:-8200},created:1700000000,attempts:3,
  actions:[{action:'retry',actor:'maya',at:1700000001,note:'<script>untrusted</script>'}]}
 const overview={csrf:'nonce',source:'demo',storage:'SQLite',as_of:'2025-02-14T09:30:00Z',
  outbox:{total:1,indexed:0,duplicates:0,cash:{paper:0,settlement:0},worker:{alive:true},
   counts:{dead:1,retry:0,pending:0,delivered:0,processing:0},kinds:['paper.order']},
  alerts:[{severity:'critical',message:'<svg>'}],workers:{risk:true,stream:true,experiments:false},
  telemetry:{routes:[],recent:[],series:[],error_pct:0,window_seconds:60,window_errors:0}}
 const esc=s=>String(s).replaceAll('<','&lt;').replaceAll('>','&gt;')
 const ops={live:()=>paper,cash:String,pnl:String,badge:esc,nav:(_,text)=>text,go:i=>calls.push({tab:i}),
  actions:s=>s,opt:(v,k)=>k,warn:(_,e)=>errors.push(e.message),
  request:async(path,body,token)=>{
   calls.push({path,body,token})
   if(path===base+'/overview')return overview
   if(path.startsWith(base+'/events?'))return {items:[event],has_more:true,next_before:17}
   if(path===base+'/events/'+id)return event
   if(body)return {...event,status:'pending',replayed:false}
   throw Error('Unexpected request')
  }}
 const context={ops,tab,document:doc,URLSearchParams,$,n:String,esc,notice:String,matchMedia:()=>({matches:false}),
  table:(heads,rows)=>rows.flat().join(' '),tiles:a=>a.join(' '),tile:(...a)=>a.join(' '),
  setTimeout:fn=>{timers.add(fn);return fn},clearTimeout:fn=>timers.delete(fn),
  FormData:function(f){return Object.entries(f.values)},accessDesk:{can:key=>key==='monitor'?monitor:recover}}
 vm.runInNewContext(source,context,{filename:'reliability.js'})
 const click=(rel,key='')=>handlers.click({target:{closest:()=>({dataset:{rel,id:key}})},stopPropagation(){}})
 const submit=(id,values={},note='Verified delivery history')=>handlers.submit({target:{id,values,elements:{
  note:{value:note,setCustomValidity(){},reportValidity(){}}}},preventDefault(){}})
 const writes=()=>calls.filter(c=>c.body)
 return {el,calls,errors,handlers,click,submit,$,writes,doc,timers}
}
async function main(){
 for(const tab of [25,26,27]){
  const ctx=fixture(tab,{paper:false})
  await flush()
  assert.deepEqual(ctx.errors,[])
  assert.match(ctx.el.innerHTML,/Read-only fictional example/)
  if(tab===27){
   assert.match(ctx.el.innerHTML,/Monitoring and recovery/)
   assert.match(ctx.el.innerHTML,/OpenTelemetry/)
   assert.match(ctx.el.innerHTML,/edgedesk.operations.recovery drill/)
  }
  assert.doesNotMatch(ctx.el.innerHTML,/id="rel-action"|Prometheus metrics|NaN|undefined/)
  assert.equal(ctx.calls.length,0)
  const denied=fixture(tab,{monitor:false})
  await flush()
  assert.equal(denied.calls.length,0)
  assert.match(denied.el.innerHTML,/cannot inspect/)
 }
 for(const [status,action] of [['delivered','replay'],['dead','retry']]){
  const c=fixture(26,{status})
  await flush()
  assert.deepEqual(c.errors,[])
  assert.match(c.el.innerHTML,/id="rel-action"/)
  assert.doesNotMatch(c.el.innerHTML,/<script>|<img|<svg>/)
  assert.match(c.el.innerHTML,/Declined/)
  c.submit('rel-action',{},'   ')
  await c.click('confirm')
  assert.equal(c.writes().length,0)
  c.submit('rel-action')
  assert.match(c.$('rel-confirm').innerHTML,/Confirm/)
  assert.equal(c.writes().length,0)
  c.handlers.input({target:{name:'note',setCustomValidity(){}}})
  await c.click('confirm')
  assert.equal(c.writes().length,0)
  c.submit('rel-action')
  await Promise.all([c.click('confirm'),c.click('confirm')])
  assert.equal(c.writes().length,1)
  assert.equal(c.writes()[0].path,base+'/events/'+id+'/'+action)
  assert.equal(c.writes()[0].token,'nonce')
  assert.equal(JSON.stringify(c.writes()[0].body),'{"note":"Verified delivery history"}')
  assert.match(c.el.innerHTML,/Delivery queued/)
 }
 for(const opts of [{recover:false},{status:'processing'},{status:'retry'}]){
  const c=fixture(26,opts)
  await flush()
  assert.doesNotMatch(c.el.innerHTML,/id="rel-action"/)
  c.submit('rel-action')
  await c.click('confirm')
  assert.equal(c.writes().length,0)
 }
 {
  const c=fixture(25)
  await flush()
  c.submit('rel-filters',{status:'retry',kind:'paper.order',trace_id:trace})
  await flush()
  assert(c.calls.some(x=>x.path.endsWith('status=retry&kind=paper.order&trace_id='+trace)))
  await c.click('next')
  assert(c.calls.some(x=>x.path.includes('before=17')))
  await c.click('inspect',trace)
  assert.equal(c.calls.at(-1).tab,27)
 }
 {
  const c=fixture(25)
  await flush()
  c.handlers.change({target:{id:'rel-auto',checked:true}})
  const tick=[...c.timers][0]
  c.timers.delete(tick)
  tick()
  await flush()
  assert.equal(c.calls.filter(r=>r.path===base+'/overview').length,2)
  assert.deepEqual(c.errors,[])
  c.handlers.change({target:{id:'rel-auto',checked:false}})
  assert.equal(c.timers.size,0)
 }
 {
  const c=fixture(27)
  await flush()
  assert.deepEqual(c.errors,[])
  assert.match(c.el.innerHTML,/Prometheus metrics/)
  assert.doesNotMatch(c.el.innerHTML,/<svg>|NaN|undefined/)
  c.handlers.change({target:{id:'rel-auto',checked:true}})
  assert.equal(c.timers.size,1)
  c.doc.activeElement={id:'search'}
  const tick=()=>{const fn=[...c.timers][0];c.timers.delete(fn);fn()}
  tick()
  assert.equal(c.calls.length,1)
  c.el.isConnected=false
  tick()
  assert.equal(c.timers.size,0)
 }
 console.log('Event monitor, recovery and health checks passed')
}
main().catch(error=>{console.error(error);process.exitCode=1})
