'use strict'
// Browser contract with disposable paper rows, no browser or network required.
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs')
const src=name=>fs.readFileSync(__dirname+'/../../frontend/js/'+name+'.js','utf8')
const source=src('close')+'\n'+src('trades')
const tick=()=>new Promise(resolve=>setImmediate(resolve))
const esc=x=>String(x??'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const csv='trade_date,execution_id,order_id,symbol,side,qty,price_inr,charges_inr\n2025-02-14,1-1,1,INFY,BUY,1,1500,'
const settings={brokerage_ppm:0,brokerage_cap_paise:0,stt_buy_ppm:1000,stt_sell_ppm:1000,
 stamp_buy_ppm:150,exchange_ppb:30700,sebi_ppm:1,gst_ppm:180000}
const intraday={...settings,brokerage_ppm:300,brokerage_cap_paise:2000,stt_buy_ppm:0,stt_sell_ppm:250,stamp_buy_ppm:30}
const trade_date='2025-02-14'
const day={trade_date,today:trade_date,csrf:'private',revision:4,version:0,settings_version:2,settings,team:true,can_import:true,can_configure:true,
 presets:{delivery:settings,intraday},csv_template:'safe-template',history:[],charges:{lines:[{id:'1-1'}],totals:{turnover:150000,total:178}}}
const expected={execution_id:'1-1',symbol:'INFY',order_id:'1',side:'BUY',qty:2,price:150000,charges:356}
const result={id:14,case_id:7,trade_date,created:trade_date,status:'completed',actor:'maya',charges:day.charges,csrf:'private',
 settings,settings_version:2,summary:{expected:1,reported:1,matched:0,exceptions:1,charges_checked:0,charges_omitted:1},
 lines:[{expected,reported:{...expected,symbol:'<unsafe>',qty:1,charges:null},match_by:'execution_id',status:'exception',issues:['qty','symbol']}]}
async function start({active=true,auditor=false,queued=false,failed=false,inbox=false}={}){
 const events={},places={},sensitive=[],requests=[],warnings=[],downloads=[],timers=[],opened=[]
 const fake=()=>({innerHTML:'',dataset:{},value:'',elements:{},focus(){},scrollIntoView(){},
  remove(){this.innerHTML=''},replaceChildren(){this.innerHTML=''},querySelector:fake})
 const get=s=>places[s]??=fake()
 const root={...fake(),classList:{add(){}},isConnected:true,querySelector:get,addEventListener:(k,fn)=>events[k]=fn}
 const tab=inbox?32:33,$=id=>id==='ops-'+tab?root:get('#'+id)
 const field=get('[name="csv_text"]')
 const config=get('#tr-rates')
 config.id='tr-rates'
 for(const k of Object.keys(settings))config.elements[k]={value:'0',form:config}
 const dayForm=get('#tr-day')
 dayForm.id='tr-day'
 dayForm.elements.trade_date={value:trade_date}
 const listing={...day,history:[],can_import:!auditor,can_configure:!auditor}
 const cases={csrf:'private',version:2,revision:22,as_of:'2025-02-17',users:['maya'],can_import:true,items:[
  {id:7,trade_batch_id:14,trade_date,age_hours:1,owner:'maya',maker:'maya',version:2,state:'investigating',actions:['submit'],
   history:[],differences:[{symbol:'INFY',execution_id:'1-1',order_id:'1',reason:'Quantity',delta_qty:-1,delta_paise:150000}]}]}
 const ops={cash:x=>'₹'+x/100,badge:esc,nav:(_,s)=>s,actions:s=>s,view:()=>'',live:()=>active,go:id=>opened.push(id),
  warn:(_,e)=>warnings.push(e.message),save:(...args)=>downloads.push(args),opt:(_,s)=>s,
  request:async(path,body,csrf)=>{
   requests.push({path,body,csrf})
   if(inbox)return cases
   if(path.endsWith('/batches/14'))return result
   if(path.endsWith('/settings'))return {...listing,settings:body.settings,settings_version:3}
   return listing
  }}
 const context={tab,ops,$,n:x=>String(x??'—'),esc,notice:s=>s,table:(_,rows,empty)=>rows.length?rows.flat().join(' '):empty,
  accessDesk:{can:()=>true,team:()=>active,user:()=>({username:'maya'})},TextEncoder,TextDecoder,
  crypto:{randomUUID:()=>'test-key'},setTimeout:fn=>timers.push(fn),clearTimeout(){},
  window:{addEventListener:(k,fn)=>events[k]=fn},
  document:{body:{dataset:{org:'<unsafe-org>',account:'demo'}},querySelectorAll:()=>[field],querySelector:get},
  FormData:class extends Map{constructor(form){super(Object.entries(form.fields))}},
  fetch:async(path,init)=>{
   const body=JSON.parse(init.body)
   sensitive.push({path,...init,body})
   if(failed)throw Error(init.body)
   const preview=path.endsWith('/preview')
   return {ok:true,json:async()=>inbox?cases:preview?{...result,id:null,case_id:null,settings:body.settings}:
    queued?{...result,status:'queued',summary:null,case_id:null}:result}
  }}
 vm.runInNewContext(source+'\n'+(inbox?'closeDesk':'tradeDesk')+'.start()',context)
 await tick()
 async function click(key,id=''){
  events.click({target:{closest:()=>({dataset:{tr:key,cl:key,id}})},stopPropagation(){}})
  await tick()
 }
 async function submit(target){
  events.submit({target,preventDefault(){}})
  await tick()
 }
 async function change(file){
  events.change({target:{type:'file',value:'file',form:{elements:{csv_text:field}},files:[file]}})
  await tick()
 }
 if(active&&!auditor&&!inbox)await click('reset')
 return {root,get,field,config,dayForm,sensitive,requests,warnings,downloads,timers,events,opened,submit,click,change}
}
async function run(){
 const demo=await start({active:false})
 assert.match(demo.root.innerHTML,/Read-only fictional example/)
 assert.doesNotMatch(demo.root.innerHTML,/<form/)
 assert.match(demo.get('#tr-lines').innerHTML,/TCS/)
 await demo.click('filter','matched')
 assert.match(demo.get('#tr-lines').innerHTML,/INFY/)
 assert.equal(demo.requests.length,0)
 const auditor=await start({auditor:true})
 assert.doesNotMatch(auditor.root.innerHTML,/Preview comparison|Review settings/)
 await auditor.click('commit')
 assert.equal(auditor.sensitive.length,0)
 const tr=await start()
 assert.equal(tr.requests[0].path,'/api/v1/trades')
 assert.match(tr.root.innerHTML,/Estimated charges/)
 assert.doesNotMatch(tr.root.innerHTML,/<unsafe-org>/)
 await tr.click('csv')
 assert.equal(tr.downloads[0][1],'safe-template')
 assert.equal(tr.config.elements.exchange_ppb.value,'0.00307')
 await tr.change({size:csv.length,arrayBuffer:async()=>new TextEncoder().encode(csv)})
 assert.equal(tr.field.value,csv)
 const form={id:'tr-file'}
 await tr.submit(form)
 assert.equal(tr.sensitive[0].path,'/api/v1/trades/preview')
 assert.deepEqual(tr.sensitive[0].body,{trade_date,revision:4,version:0,settings_version:2,settings,csv_text:csv})
 assert.match(tr.get('#tr-report').innerHTML,/omit charges/)
 assert.match(tr.get('#tr-report').innerHTML,/Confirm import/)
 assert.match(tr.get('#tr-lines').innerHTML,/&lt;unsafe&gt;/)
 assert.doesNotMatch(tr.get('#tr-lines').innerHTML,/<unsafe>/)
 tr.events.input({target:{form}})
 await tr.click('commit')
 assert.equal(tr.sensitive.length,1)
 await tr.submit(form)
 await tr.click('commit')
 const entry=tr.sensitive[2]
 assert.equal(entry.path,'/api/v1/trades/import')
 assert.equal(entry.headers['X-Edge-CSRF'],'private')
 assert.equal(entry.headers['Idempotency-Key'],'test-key')
 assert.equal(entry.cache,'no-store')
 assert.equal(tr.field.value,'')
 assert.match(tr.get('#tr-history').innerHTML,/Case #7/)
 await tr.click('download')
 assert.equal(JSON.parse(tr.downloads[1][1]).id,14)
 assert.doesNotMatch(tr.downloads[1][1],/private|csv_text/)
 await tr.click('case','7')
 assert.deepEqual(tr.opened,[32])
 assert.deepEqual(tr.warnings,[])
 await tr.click('preset','intraday')
 tr.field.value=csv
 await tr.submit(form)
 assert.deepEqual(tr.sensitive[3].body.settings,intraday)
 assert.doesNotMatch(tr.get('#tr-report').innerHTML,/Confirm import/)
 await tr.click('commit')
 assert.equal(tr.sensitive.length,4)
 tr.config.elements.sebi_ppm.value='0.00001'
 await tr.submit(tr.config)
 assert.match(tr.warnings.pop(),/4 decimal/)
 tr.config.elements.sebi_ppm.value='0.0001'
 await tr.submit(tr.config)
 assert.equal(tr.requests.length,1)
 await tr.click('save')
 assert.equal(tr.requests[1].path,'/api/v1/trades/settings')
 assert.deepEqual(JSON.parse(JSON.stringify(tr.requests[1].body)),{settings_version:2,trade_date,settings:intraday})
 assert.doesNotMatch(JSON.stringify(tr.requests),/csv_text/)
 assert.equal(tr.field.value,csv)
 tr.dayForm.elements.trade_date.value='2025-02-12'
 await tr.submit(tr.dayForm)
 assert.equal(tr.requests[2].path,'/api/v1/trades?trade_date=2025-02-12')
 tr.events.pagehide()
 assert.equal(tr.field.value,'')
 await tr.change({size:262145})
 assert.match(tr.warnings.pop(),/256 KiB/)
 const job=await start({queued:true})
 job.field.value=csv
 await job.submit(form)
 await job.click('commit')
 assert.match(job.get('#tr-report').innerHTML,/queued/)
 job.timers[0]()
 await tick()
 assert.equal(job.requests.at(-1).path,'/api/v1/trades/batches/14')
 assert.match(job.get('#tr-report').innerHTML,/Open case #7/)
 const fail=await start({failed:true})
 fail.field.value=csv
 await fail.submit(form)
 assert.match(fail.warnings[0],/Check import history/)
 assert.doesNotMatch(fail.warnings[0],/INFY/)
 const inbox=await start({inbox:true})
 assert.match(inbox.root.innerHTML,/View batch #14/)
 assert.doesNotMatch(inbox.root.innerHTML,/Approved correction ID/)
 const proof=csv+'\n'.repeat(17000)
 const target={id:'rc-submit',dataset:{case:'7'},elements:{csv_text:{value:proof}},fields:{note:'Checked all fills',csv_text:proof},insertAdjacentHTML(){}}
 await inbox.submit(target)
 await inbox.click('confirm')
 assert.equal(inbox.sensitive[0].path,'/api/v1/cases/7/submit')
 assert.equal(inbox.sensitive[0].body.csv_text.length,proof.trim().length)
 assert.equal(target.elements.csv_text.value,'')
 await inbox.click('batch','14')
 assert.deepEqual(inbox.opened,[33])
 console.log('Tradebook, cost settings, batch polling and case review checks passed')
}
run().catch(e=>{console.error(e);process.exitCode=1})
