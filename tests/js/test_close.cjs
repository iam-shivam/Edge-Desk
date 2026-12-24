'use strict'
// Exercise the browser controller without network access, browser binaries or private records.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs')
const source=fs.readFileSync(__dirname+'/../../frontend/js/close.js','utf8')+'\ncloseDesk.start()'
const tick=()=>new Promise(done=>setImmediate(done))
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const daily={enabled:true,today:'2025-02-14',version:7,mode:'override',can_manage:true,csrf:'safe',
 next_due:'2025-02-17T16:00:00+05:30',max_attempts:3,supervisor:{running:true,interval_seconds:60,last_scan:null},
 accounts:[{org:'home',account:'main',status:'waiting'}],history:[],jobs:[
  {date:'2025-02-14',status:'failed',version:3,attempts:3,message:'<unsafe>',can_retry:true},
  {date:'2025-02-13',status:'missed',version:1,attempts:0,can_retry:false}]}
const diff={symbol:'CASH',reason:'Amount mismatch',account_paise:10000000,statement_paise:9950000,delta_paise:-50000}
const item={id:7,version:2,state:'investigating',age_hours:25,owner:'maya',maker:'maya',stale:false,actions:['assign','note','submit'],
 differences:[diff],history:[{actor:'maya',at:'2025-02-11T13:04:00+05:30',note:'<script>bad</script>',action:'import',state:'open'}],
 escalated:true,severity:'high',approval_id:3}
const cases={csrf:'safe',version:6,revision:11,as_of:'2025-02-14',can_import:true,users:['maya','diya'],items:[item]}
const csv='symbol,qty,amount_inr\nCASH,0,99500.00',note='Verified statement'
async function open(tab,data,{live=true,team=true,role='admin',fail=false}={}){
 const events={},requests=[],sensitive=[],errors=[],places={}
 const fake=()=>({innerHTML:'',remove(){this.innerHTML=''},replaceChildren(){this.innerHTML=''},focus(){},
  scrollIntoView(){},querySelector(){return fake()}})
 const root={...fake(),classList:{add(){}},isConnected:true,dataset:{},addEventListener:(key,fn)=>events[key]=fn,
  querySelector:sel=>places[sel]??=fake()}
 const $=id=>id==='ops-'+tab?root:root.querySelector('#'+id)
 const ops={live:()=>live,view:()=>'',cash:v=>'₹'+v/100,badge:esc,nav:(_,title)=>title,
  opt:(id,s,on)=>'['+esc(s)+(on?'*':'')+']',actions:x=>x,warn:(_,err)=>errors.push(err.message),
  request:async(path,body,csrf)=>{requests.push({path,body,csrf});return data}}
 const can=p=>({book:['admin','risk','auditor','trader'],settle:['admin','risk','trader'],risk:['admin','risk']})[p]?.includes(role)
 const cached={value:csv}
 const context={tab,$,window:{addEventListener:(name,fn)=>events[name]=fn},document:{
  body:{dataset:{org:'quant',account:'sandbox'}},querySelector:root.querySelector,querySelectorAll:()=>[cached]},
  ops,esc,n:String,notice:x=>x,
  table:(_,rows)=>rows.flat().join(' '),accessDesk:{team:()=>team,can,user:()=>({username:'maya',role})},
  crypto:{randomUUID:()=>'new-attempt'},TextEncoder,TextDecoder,
  FormData:class extends Map{constructor(form){super(Object.entries(form.fields))}},
  fetch:async(path,init)=>{
   sensitive.push({path,...init,body:JSON.parse(init.body)})
   if(fail)throw Error(init.body)
   return {ok:true,json:async()=>data}
  }}
 vm.runInNewContext(source,context,{filename:'close.js'})
 await tick()
 async function click(cl,id=''){
  events.click({target:{closest:()=>({dataset:{cl,id}})},stopPropagation(){}})
  await tick()
 }
 async function submit(id,fields,attributes={}){
  const form={id,fields,dataset:{case:'7',...attributes},elements:{csv_text:{value:fields.csv_text||''}},
   insertAdjacentHTML:(_,html)=>{$('cl-confirm').innerHTML=html}}
  events.submit({target:form,preventDefault(){}})
  await tick()
  return form
 }
 async function change(fields){
  events.change({target:{closest:()=>false,...fields}})
  await tick()
 }
 return {root,$,requests,sensitive,errors,click,submit,change,events,cached}
}
async function test(){
 for(const tab of [31,32]){
  const demo=await open(tab,null,{live:false,team:false})
  assert.match(demo.root.innerHTML,/Read-only fictional example/)
  assert.doesNotMatch(demo.root.innerHTML,/<form/)
  assert.equal(demo.requests.length,0)
  if(tab===32){
   await demo.click('case','41')
   assert.match(demo.root.innerHTML,/Case #41/)
   assert.doesNotMatch(demo.root.innerHTML,/<form/)
  }
 }
 const desk=await open(31,daily)
 assert.equal(desk.requests[0].path,'/api/v1/daily-close')
 assert.match(desk.root.innerHTML,/Workspace status/)
 assert.match(desk.root.innerHTML,/&lt;unsafe&gt;/)
 assert.doesNotMatch(desk.root.innerHTML,/<unsafe>/)
 assert.equal(desk.root.innerHTML.match(/data-cl="retry"/g).length,1)
 const degraded=await open(31,{...daily,supervisor:{...daily.supervisor,healthy:false}})
 assert.match(degraded.root.innerHTML,/last scan encountered/)
 await desk.submit('dc-policy',{reason:'Pause for maintenance'})
 assert.equal(desk.requests.length,1)
 await desk.click('cancel')
 await desk.click('confirm')
 assert.equal(desk.requests.length,1)
 await desk.submit('dc-policy',{reason:'Pause for maintenance'})
 await desk.click('confirm')
 assert.deepEqual(JSON.parse(JSON.stringify(desk.requests[1])),{path:'/api/v1/daily-close/policy',
  body:{version:7,enabled:false,reason:'Pause for maintenance'},csrf:'safe'})
 await desk.click('retry','2025-02-14')
 assert.match(desk.$('dc-retry-area').innerHTML,/id="dc-retry"/)
 await desk.submit('dc-retry',{reason:'Service restored'},{date:'2025-02-14'})
 await desk.click('confirm')
 assert.equal(desk.requests[2].body.version,3)
 assert.equal(desk.requests[2].path,'/api/v1/daily-close/retry')
 assert.equal(desk.requests[2].body.date,'2025-02-14')
 const observer=await open(31,daily,{role:'auditor'})
 assert.doesNotMatch(observer.root.innerHTML,/id="dc-policy"|data-cl="retry"/)
 const personal=await open(31,daily,{team:false})
 assert.match(personal.root.innerHTML,/id="dc-policy"/)
 const personalCases=await open(32,null,{team:false})
 assert.equal(personalCases.requests.length,0)
 const auditor=await open(32,{...cases,can_import:false,items:[{...item,actions:[]}]},{role:'auditor'})
 assert.doesNotMatch(auditor.root.innerHTML,/<form/)
 const inbox=await open(32,cases)
 assert.equal(inbox.requests[0].path,'/api/v1/cases')
 assert.match(inbox.root.innerHTML,/Escalated/)
 assert.match(inbox.root.innerHTML,/Case #7/)
 assert.match(inbox.root.innerHTML,/&lt;script&gt;bad/)
 assert.doesNotMatch(inbox.root.innerHTML,/<script>/)
 await inbox.change({name:'state',value:'resolved',closest:()=>true})
 assert.match(inbox.root.innerHTML,/No matching cases/)
 await inbox.change({name:'state',value:'',closest:()=>true})
 assert.match(inbox.root.innerHTML,/Case #7/)
 const imported=await inbox.submit('rc-import',{csv_text:csv})
 assert.equal(inbox.sensitive.length,0)
 await inbox.click('confirm')
 assert.equal(imported.elements.csv_text.value,'')
 const call=inbox.sensitive[0]
 assert.equal(call.path,'/api/v1/cases/import')
 assert.equal(call.headers['Idempotency-Key'],'new-attempt')
 assert.equal(call.headers['X-Edge-CSRF'],'safe')
 assert.deepEqual(call.body,{as_of:cases.as_of,revision:11,version:6,csv_text:csv})
 assert.equal(call.cache,'no-store')
 await inbox.submit('rc-assign',{owner:'diya',note})
 await inbox.click('confirm')
 assert.equal(inbox.requests[1].path,'/api/v1/cases/7/assign')
 assert.equal(inbox.requests[1].body.case_version,2)
 assert.equal(inbox.requests[1].body.owner,'diya')
 await inbox.submit('rc-note',{note})
 inbox.events.input()
 await inbox.click('confirm')
 assert.equal(inbox.requests.length,2)
 await inbox.submit('rc-submit',{note,approval_id:'5',csv_text:csv})
 await inbox.click('confirm')
 assert.equal(inbox.sensitive[1].body.approval_id,5)
 assert.equal(inbox.sensitive[1].body.case_version,2)
 assert.equal(inbox.sensitive[1].path,'/api/v1/cases/7/submit')
 assert(!JSON.stringify(inbox.requests).includes('99500.00'))
 const proof={action:'submit',as_of:'2025-02-14',revision:22,version:18,approval_id:6,actor:'maya',state:'pending_review'}
 const stale=await open(32,{...cases,items:[{...item,actions:['review'],stale:true,state:'pending_review',history:[proof]}]})
 assert.match(stale.root.innerHTML,/ledger r22 · book v18/)
 assert.match(stale.root.innerHTML,/Correction #6/)
 assert.doesNotMatch(stale.root.innerHTML,/Approve resolution/)
 await stale.submit('rc-review',{note,decision:'approve'})
 await stale.click('confirm')
 assert.equal(stale.requests.length,1)
 assert.match(stale.errors[0],/fresh statement/)
 await stale.submit('rc-review',{note,decision:'return'})
 await stale.click('confirm')
 assert.equal(stale.requests[1].path,'/api/v1/cases/7/review')
 assert.equal(stale.requests[1].body.decision,'return')
 const uploaded={value:'',focus(){}}
 const field={type:'file',value:'input',form:{elements:{csv_text:uploaded}},files:[{size:csv.length,arrayBuffer:async()=>new TextEncoder().encode(csv)}]}
 await inbox.change(field)
 assert.equal(uploaded.value,csv)
 await inbox.change({...field,files:[{size:16385}]})
 assert.equal(uploaded.value,'')
 assert.match(inbox.errors[0],/16 KiB/)
 const failure=await open(32,cases,{fail:true})
 const form=await failure.submit('rc-import',{csv_text:csv})
 await failure.click('confirm')
 assert.equal(form.elements.csv_text.value,'')
 assert.match(failure.errors[0],/response was lost/)
 assert(!failure.errors[0].includes('99500.00'))
 assert(!failure.root.innerHTML.includes('99500.00'))
 failure.events.pagehide()
 assert.equal(failure.cached.value,'')
 console.log('Daily close and reconciliation inbox checks passed')
}
test().catch(error=>{console.error(error);process.exitCode=1})
