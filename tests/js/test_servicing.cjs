// Account UI contracts for announcements, approvals, NAV marks and revisions.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const source=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/servicing.js'),'utf8')
const tick=()=>new Promise(resolve=>setImmediate(resolve))
const esc=value=>String(value??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
const day='2025-02-14'
const item={id:8,symbol:'INFY',kind:'DIVIDEND',reference:'ABC-01',status:'frozen',amount:502,
 announcement_date:'2025-01-01',ex_date:'2025-02-11',record_date:'2025-02-11',payment_date:day,
 held:10,cash_delta:5020,share_delta:0,version:2,maker:'maya',history:[{actor:'maya',action:'import',note:'<untrusted>'}]}
const shared={team:true,csrf:'not-for-export',today:day}
const report={as_of:day,complete:true,nav:1040400,initial:1000000,positions:[{symbol:'INFY',qty:10,
 delivered_qty:10,pending_qty:0,mark_source:'manual',income:200,mark:104040,market_value:1040400}],warnings:[],
 performance:{start_nav:1000000,pnl:40400,income:200,price_pnl:40200,flow:0,start_date:'2025-02-13',
 return_pct:4.04,total_return_pct:4.04,attribution:[{symbol:'INFY',price_pnl:40200,pnl:40400,contribution_pct:4.04}]}}
const manual={reference:'ABC-01',symbol:'INFY',kind:'DIVIDEND',amount:'5.02',
 announcement_date:'2025-01-01',ex_date:'2025-02-11',record_date:'2025-02-11',payment_date:day}
async function start(tab,{demo=false,auditor=false,blocked=false,paid=false}={}){
 const actions=auditor?[]:paid?['reconcile']:['approve','return','amend','cancel']
 const record=paid?{...item,actions,status:'paid',case_id:23,case_state:'open',reported_cash:3000,reported_shares:0}:{...item,actions}
 const events={...shared,items:[record],symbols:['INFY'],can_import:!auditor,can_manage:!auditor}
 const value={...shared,revision:10,version:7,action_version:4,snapshot_version:11,can_save:!auditor,
  report:blocked?{...report,complete:false,nav:null,performance:null,warnings:['<bad quote>']}:report,
  history:[{id:11,as_of:day,nav:report.nav,performance:report.performance,actor:'maya'}]}
 const handlers={},reads=[],writes=[],errors=[],downloads=[],opened=[],nodes=new Map()
 function get(key){
  if(!nodes.has(key))nodes.set(key,{key,dataset:{},classList:{add(){}},isConnected:true,innerHTML:'',
   addEventListener:(name,fn)=>handlers[name]=fn,querySelector:get,scrollIntoView(){},focus(){},remove(){this.innerHTML=''},
   insertAdjacentHTML:(_,html)=>{get('#sv-confirm').innerHTML=html},replaceChildren(){this.innerHTML=''}})
  return nodes.get(key)
 }
 const root=get('root')
 const context={tab,window:{},document:{body:{dataset:{org:'<unsafe>',account:'demo'}}},$:()=>root,
  accessDesk:{can:()=>true},ops:{view(){},live:()=>!demo,actions:x=>x,nav:(i,title)=>title,pnl:v=>v,
   cash:v=>Number.isFinite(v)?'₹'+v/100:'—',badge:esc,opt:(_,label)=>esc(label),warn:(el,e)=>errors.push(e.message),
   save:(...args)=>downloads.push(args),request:async url=>{
    reads.push(url)
    if(url.endsWith('/snapshots/11'))return {...shared,id:11,report,actor:'maya'}
    return tab===34?events:value
   }},
  closeDesk:{detailTable:(_,rows,empty)=>rows.length?rows.flat().join(' '):empty,time:()=>'',openCase:id=>opened.push(id),
    fileChange:async(input,bytes)=>{input.bytes=bytes}},
  esc,n:x=>Number.isFinite(x)?x.toFixed(2):'—',notice:x=>x,nseUI:{result:{symbol:'INFY',actions:[{date:day,type:'Dividend',detail:'<notice>'}]}},D:{},
  TextEncoder,crypto:{randomUUID:()=>String(writes.length+1)},FormData:class extends Map{constructor(form){super(Object.entries(form.fields))}},
  fetch:async(url,init)=>{
   const body=JSON.parse(init.body)
   writes.push({url,body,headers:init.headers})
   return {ok:true,json:async()=>tab===34?events:{...value,report}}
  }}
 vm.runInNewContext(source+'\nservicingDesk.start()',context)
 await tick()
 async function click(sv,id=''){
  handlers.click({stopPropagation(){},target:{closest:()=>({dataset:{sv,id:String(id)}})}})
  await tick()
 }
 async function submit(id,fields,operation=''){
  handlers.submit({preventDefault(){},target:{id,dataset:{operation},fields,elements:{csv_text:{value:fields.csv_text}},
   insertAdjacentHTML:get('form').insertAdjacentHTML}})
  await tick()
 }
 return {root,get,handlers,reads,writes,errors,downloads,opened,click,submit}
}
async function checkEvents(){
 const demo=await start(34,{demo:true})
 assert.match(demo.root.innerHTML,/Read-only fictional/)
 assert.match(demo.get('#sv-detail').innerHTML,/₹500/)
 assert.doesNotMatch(demo.root.innerHTML,/<form/)
 await demo.click('event',4)
 assert.match(demo.get('#sv-detail').innerHTML,/Reported credit/)
 assert.equal(demo.reads.length,0)
 const auditor=await start(34,{auditor:true})
 assert.doesNotMatch(auditor.root.innerHTML,/Register an event/)
 await auditor.click('action','approve')
 await auditor.submit('sv-command',{note:'Unauthorized'},'approve')
 await auditor.click('confirm')
 assert.equal(auditor.writes.length,0)
 const page=await start(34)
 assert.equal(page.reads[0],'/api/v1/corporate-actions')
 assert.match(page.root.innerHTML,/&lt;notice&gt;/)
 assert.doesNotMatch(page.root.innerHTML,/<unsafe>/)
 assert.match(page.get('#sv-detail').innerHTML,/&lt;untrusted&gt;/)
 await page.click('template')
 assert.match(page.downloads[0][1],/^reference,symbol,kind,announcement_date/)
 const input={type:'file'}
 page.handlers.change({target:input})
 await tick()
 assert.equal(input.bytes,65536)
 await page.submit('sv-manual',{...manual,amount:'5.007'})
 assert.match(page.errors.pop(),/decimal/)
 await page.submit('sv-manual',{...manual,record_date:'2025-05-01'})
 assert.match(page.errors.pop(),/order/)
 await page.submit('sv-manual',manual)
 assert.match(page.get('#sv-confirm').innerHTML,/5.02/)
 assert.equal(page.writes.length,0)
 page.handlers.input({target:{}})
 await page.click('confirm')
 assert.equal(page.writes.length,0)
 await page.submit('sv-manual',manual)
 await page.click('confirm')
 const created=page.writes[0]
 assert.equal(created.url,'/api/v1/corporate-actions/import')
 assert.match(created.body.csv_text,/ABC-01,INFY,DIVIDEND,2025-01-01,2025-02-11,2025-02-11,2025-02-14,5.02,,/)
 assert.equal(created.headers['X-Edge-CSRF'],'not-for-export')
 assert.ok(created.headers['Idempotency-Key'])
 await page.submit('sv-import',{csv_text:'x'.repeat(65537)})
 assert.match(page.errors.pop(),/64 KiB/)
 await page.click('action','amend')
 await page.submit('sv-amend',{...manual,kind:'BONUS',numerator:'1',denominator:'2',note:'Updated notice'})
 await page.click('confirm')
 assert.match(page.writes[1].body.csv_text,/ABC-01,INFY,BONUS,.*,,1,2/)
 assert.equal(page.writes[1].body.version,2)
 await page.click('action','approve')
 await page.submit('sv-command',{note:'Verified the record date'},'approve')
 assert.match(page.get('#sv-confirm').innerHTML,/Authorize the local worker/)
 await page.click('confirm')
 assert.equal(page.writes[2].url,'/api/v1/corporate-actions/8/approve')
 const paid=await start(34,{paid:true})
 await paid.click('case',23)
 assert.deepEqual(paid.opened,['23'])
 await paid.submit('sv-command',{reported_cash:'42.07',reported_shares:'0',note:'Credit is short'},'reconcile')
 await paid.click('confirm')
 assert.deepEqual(paid.writes[0].body,{version:2,note:'Credit is short',reported_cash:4207,reported_shares:0})
 await paid.click('export')
 assert.doesNotMatch(paid.downloads[0][1],/not-for-export/)
 assert.deepEqual(page.errors,[])
 assert.deepEqual(paid.errors,[])
}
async function checkPortfolio(){
 const demo=await start(35,{demo:true})
 assert.match(demo.root.innerHTML,/Performance attribution/)
 assert.match(demo.root.innerHTML,/<polyline/)
 assert.doesNotMatch(demo.root.innerHTML,/NaN|Infinity|<form/)
 await demo.click('curve','return')
 assert.match(demo.get('#sv-curve').innerHTML,/Linked return/)
 assert.equal(demo.reads.length,0)
 await demo.click('download')
 const r=JSON.parse(demo.downloads[0][1]).report
 assert.equal(r.nav,r.net_cash+r.market_value+r.dividend_receivable)
 assert.equal(r.nav,r.initial+r.adjustments+r.positions.reduce((sum,x)=>sum+x.pnl,0))
 assert.equal(r.performance.pnl,r.performance.attribution.reduce((sum,x)=>sum+x.pnl,0))
 const auditor=await start(35,{auditor:true})
 assert.doesNotMatch(auditor.root.innerHTML,/Save snapshot/)
 await auditor.click('save')
 await auditor.click('confirm')
 assert.equal(auditor.writes.length,0)
 const p=await start(35,{blocked:true})
 assert.equal(p.reads[0],'/api/v1/nav')
 assert.match(p.root.innerHTML,/&lt;bad quote&gt;/)
 assert.doesNotMatch(p.root.innerHTML,/Save snapshot/)
 await p.submit('sv-marks',{INFY:'2.0001'})
 assert.match(p.errors.pop(),/decimal/)
 await p.submit('sv-marks',{INFY:'1040.40'})
 assert.equal(p.writes[0].url,'/api/v1/nav/preview')
 assert.deepEqual(p.writes[0].body,{today:day,revision:10,version:7,action_version:4,snapshot_version:11,marks:{INFY:104040}})
 assert.match(p.root.innerHTML,/Save snapshot/)
 await p.click('save')
 assert.match(p.get('#sv-confirm').innerHTML,/supersedes snapshot #11/)
 await p.click('confirm')
 assert.equal(p.writes[1].url,'/api/v1/nav/snapshot')
 assert.deepEqual(p.writes[1].body,p.writes[0].body)
 await p.click('snapshot',11)
 assert.equal(p.reads[1],'/api/v1/nav/snapshots/11')
 assert.doesNotMatch(p.root.innerHTML,/Save snapshot/)
 await p.click('download')
 assert.equal(JSON.parse(p.downloads[0][1]).id,11)
 assert.doesNotMatch(p.downloads[0][1],/not-for-export/)
 await p.click('current')
 p.handlers.input({target:{form:{id:'sv-marks'}}})
 await p.click('save')
 assert.match(p.errors.pop(),/Preview your edited prices/)
 assert.deepEqual(p.errors,[])
}
checkEvents().then(checkPortfolio).then(()=>console.log('Corporate action, NAV and attribution checks passed'))
 .catch(e=>{console.error(e);process.exitCode=1})
