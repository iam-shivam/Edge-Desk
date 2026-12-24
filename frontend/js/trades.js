'use strict'
// Paper executions and indicative costs. Never put a statement in the shared retry map.
const tradeDesk=(()=>{
 const {view,live,nav,actions,cash,badge,request,save,warn}=ops
 const {tradeFile,tradeLimit,fileChange,detailTable,time}=closeDesk
 const api='/api/v1/trades'
 const components={brokerage:'Brokerage',stt:'STT',stamp:'Stamp duty',exchange:'Exchange',gst:'GST',sebi:'SEBI'}
 const names={brokerage_ppm:'Brokerage',brokerage_cap_paise:'Cap per order',stt_buy_ppm:'STT on buys',
  stt_sell_ppm:'STT on sells',stamp_buy_ppm:'Stamp duty on buys',exchange_ppb:'Exchange fee',sebi_ppm:'SEBI fee',gst_ppm:'GST on eligible fees'}
 const issues={duplicate:'Duplicate',missing:'Missing',unexpected:'Unexpected',ambiguous:'Ambiguous',
  side:'Side',order_id:'Order',symbol:'Symbol',qty:'Quantity',price:'Price',charges:'Charges'}
 const btn=(key,text,id='',cls='')=>`<button type="button" data-tr="${key}" data-id="${esc(id)}" class="${cls}">${text}</button>`
 const submit=text=>`<button type="submit" class="ops-primary">${text}</button>`
 const heading=(title,right='')=>`<div class="row cl-heading"><h2>${title}</h2>${right}</div>`
 const same=(a,b)=>Object.keys(names).every(k=>a[k]===b[k])
 const preset=(d,settings)=>Object.entries(d.presets).find(([,v])=>same(v,settings))?.[0]||'custom'
 let target=null
 function openBatch(id){
  target=Number(id)
  try{ops.go(33)}finally{target=null}
 }
 // HTML inputs use percent or INR. Convert the decimal text directly to integer units.
 const places=k=>k.endsWith('_paise')?2:k.endsWith('_ppb')?7:4
 const unit=k=>places(k)===2?'₹':'%'
 function display(k,value){
  const p=places(k),s=String(value).padStart(p+1,'0')
  return (s.slice(0,-p)+'.'+s.slice(-p)).replace(/\.?0+$/,'')
 }
 function rates(form){
  const result={}
  for(const [k,label] of Object.entries(names)){
   const raw=form.elements[k].value.trim(),p=places(k)
   const [whole,frac='']=raw.split('.')
   if(!/^(?:\d+\.?\d*|\.\d+)$/.test(raw)||frac.length>p)throw Error(label+' needs a positive number or zero with up to '+p+' decimal places.')
   const value=Number(whole+frac.padEnd(p,'0'))
   if(value>(p===2?100000000:100*10**p))throw Error(label+' exceeds '+(p===2?'₹10,00,000.':'100%.'))
   result[k]=value
  }
  return result
 }
 function sample(){
  const trade_date='2025-02-14'
  const settings={brokerage_ppm:0,brokerage_cap_paise:0,stt_buy_ppm:1000,stt_sell_ppm:1000,stamp_buy_ppm:150,exchange_ppb:30700,sebi_ppm:1,gst_ppm:180000}
  const fills=[['INFY','BUY',10,150000],['RELIANCE','SELL',8,125000],['TCS','BUY',4,400000]]
  const fees=[[46,1,8,225,1500,1780,-1501780],[31,1,6,0,1000,1038,998962],[49,2,9,240,1600,1900,-1601900]]
  const charges={lines:fees.map(([exchange,sebi,gst,stamp,stt,total,net_cash],i)=>({
   id:(i+1)+'-'+(i+1),turnover:fills[i][2]*fills[i][3],brokerage:0,exchange,sebi,gst,stamp,stt,total,net_cash})),
   totals:{turnover:4100000,brokerage:0,exchange:126,sebi:4,gst:23,stamp:465,stt:4100,total:4718,net_cash:-2104718}}
  const lines=fills.map(([symbol,side,qty,price],i)=>{
   const expected={symbol,side,qty,price,trade_date,order_id:String(i+1),execution_id:charges.lines[i].id,charges:charges.lines[i].total}
   return {expected,reported:{...expected,price:price+(i===2?100:0)},status:i===2?'exception':'matched',issues:i===2?['price']:[],match_by:'execution_id'}
  })
  const summary={expected:3,reported:3,matched:2,exceptions:1,charges_checked:3,charges_omitted:0}
  return {trade_date,charges,settings,presets:{delivery:settings},settings_version:1,history:[],
   example:{id:1,settings,trade_date,charges,lines,summary,status:'completed'}}
 }
 function top(d,active){
  const {org,account}=document.body.dataset
  const scope=d.team?`<code>${esc(org||'home')} / ${esc(account||'main')}</code>`:badge('Personal')
  const date=active?`<form id="tr-day" class="actions">
    <label>Trade date <input type="date" name="trade_date" value="${esc(d.trade_date)}" max="${esc(d.today)}" required></label>
    <button type="submit">Load day</button></form>`:badge(d.trade_date)
  return `<div class="row ops-top">${actions((active?scope:badge('Fictional example','due'))+date)}
    ${actions(nav(21,'Settlement')+(d.team?nav(32,'Reconciliation inbox'):'')+(active?btn('refresh','Refresh'):''))}</div>
    ${active?'':notice('Read-only fictional example. Open <code>PaperDesk.cmd</code> to compare your paper trades.') }`
 }
 function chargeChart(charges){
  const t=charges.totals
  let start=0
  const legend=[],rects=[]
  for(const [key,title] of Object.entries(components)){
   const width=t.total?100*t[key]/t.total:0
   if(width)rects.push(`<rect class="tr-${key}" x="${start}" width="${width}" height="8"/>`)
   start+=width
   legend.push(`<div><span><i class="tr-${key}"></i>${title}</span><strong>${cash(t[key])}</strong></div>`)
  }
  return `<div class="tr-fees"><div class="tr-total"><strong>${cash(t.total)}</strong>
    <small>${t.turnover?n(t.total*100/t.turnover,4)+'% of turnover':'No turnover'}</small></div>
    <svg aria-hidden="true" width="100%" height="8" viewBox="0 0 100 8" preserveAspectRatio="none">${rects.join('')}</svg>
    <div class="tr-legend">${legend.join('')}</div>
    <div class="row"><span>Turnover</span><strong>${cash(t.turnover)}</strong></div>
    <div class="row"><span>Estimated net cash flow</span><strong>${cash(t.net_cash)}</strong></div></div>`
 }
 function breakdown(charges){
  return `<details class="tr-break"><summary>Charges by execution · ${n(charges.lines.length)} fills</summary><div></div></details>`
 }
 function chargePage(panel,charges,page){
  const start=page*pageSize,end=Math.min(start+pageSize,charges.lines.length)
  const controls=charges.lines.length>pageSize?actions((page?btn('fees','Previous',page-1):'')+
   `<small>${n(start+1)}–${n(end)} of ${n(charges.lines.length)}</small>`+(end<charges.lines.length?btn('fees','Next',page+1):'')):''
  panel.querySelector('div').innerHTML=controls+detailTable(
   ['Fill','Turnover',...Object.values(components),'Total','Net cash'],charges.lines.slice(start,end).map(x=>[
    esc(x.id),cash(x.turnover),...Object.keys(components).map(k=>cash(x[k])),cash(x.total),cash(x.net_cash)]),'No paper fills for this day.')
 }
 function rateTable(settings){
  return `<div class="tr-legend">${Object.entries(names).map(([k,title])=>
   `<div><span>${title}</span><strong>${unit(k)==='₹'?settings[k]?cash(settings[k]):'Uncapped':display(k,settings[k])+'%'}</strong></div>`).join('')}</div>`
 }
 function ratePanel(d){
  const tag=badge(preset(d,d.settings))+'<small>Current · v'+n(d.settings_version)+'</small>'
  const fields=Object.entries(names).map(([k,title])=>`<label>${title} (${unit(k)})
   <input name="${k}" type="text" inputmode="decimal" maxlength="15" value="${display(k,d.settings[k])}" required></label>`)
  const editable=d.can_import||d.can_configure
  return `<section class="tr-schedule"><details><summary>Brokerage &amp; tax settings ${tag}</summary>
   <p>Use one product for the whole day. Rates are examples. Check them for the trade date. A zero cap means unlimited brokerage. GST applies to brokerage, exchange and SEBI fees.</p>
   ${editable?`<form id="tr-rates" autocomplete="off">
   ${actions(btn('preset','Use delivery','delivery')+btn('preset','Use intraday','intraday')+btn('reset','Reset to saved'))}
   <div class="tr-fields">${fields.join('')}</div>
   ${actions((d.can_configure?submit('Review settings'):'')+'<small>Preview with these rates before saving. Import requires saved account settings.</small>')}
   <div id="tr-confirm"></div></form>`:rateTable(d.settings)}</details>
   <div id="tr-dirty" role="status"></div></section>`
 }
 function intake(d){
  return `<section>${heading('Compare executions',btn('csv','Export paper CSV'))}
   ${d.can_import?`<form id="tr-file" autocomplete="off">
    <small>Match an external tradebook against paper fills for <strong>${esc(d.trade_date)}</strong> IST.</small>
    ${tradeFile()}<details><summary>Matching rules</summary>
    <p>Map IDs to paper orders. Use one row per execution, including partial fills. A blank execution ID uses the order for matching. Blank charges skip fee checks. Export the paper CSV as a format guide.</p></details>
    ${actions(submit('Preview comparison')+btn('clear','Clear'))}</form>`:
   '<p>Your role can view execution reports. Importing requires a trader, risk manager or administrator.</p>'}
   ${!d.charges.lines.length?notice('No fills for this date. Choose another day or record a fill in Paper desk.'):''}</section>`
 }
 function history(d){
  return `<section>${heading('Import history',badge('This account'))}${detailTable(
   ['Batch','Trade date','Imported · IST','Operator','Schedule','Matched','Exceptions','Status','Review'],
   d.history.map(h=>[btn('batch','#'+esc(h.id),h.id),esc(h.trade_date),time(h.created),esc(h.actor),'v'+n(h.settings_version),
    n(h.summary?.matched),n(h.summary?.exceptions),badge(h.status,h.status==='failed'?'bad':h.status==='completed'?'ok':'due'),
    h.case_id?btn('case','Case #'+esc(h.case_id),h.case_id):'—']),'No imports yet. Preview a tradebook to get started.')}</section>`
 }
 function entry(x){
  if(!x)return '—'
  return `<strong>${esc(x.symbol)} · ${esc(x.side)}</strong><small>Order ${esc(x.order_id)} · Fill ${esc(x.execution_id||'—')}</small>
   <div>${n(x.qty)} × ${cash(x.price)}</div><small>Fees ${x.charges==null?'omitted':cash(x.charges)}</small>`
 }
 const pageSize=40
 function comparison(r,filter,page){
  const lines=r.lines.filter(x=>filter==='all'||x.status===filter)
  const choices=[['exception','Exceptions'],['matched','Matched'],['all','All lines']].map(([key,title])=>
   `<button type="button" data-tr="filter" data-id="${key}" aria-pressed="${key===filter}">${title}</button>`).join('')
  const start=pageSize*page,end=Math.min(start+pageSize,lines.length)
  const pageButtons=lines.length>pageSize?actions((start?btn('page','Previous',page-1):'')+
   `<small>${n(start+1)}–${n(end)} of ${n(lines.length)}</small>`+(end<lines.length?btn('page','Next',page+1):'')):''
  return `<div class="row tr-pages">${actions(choices)}${pageButtons}</div>${detailTable(
   ['Match by','Paper fill','Tradebook','Result'],lines.slice(start,end).map(x=>[
    x.match_by==='execution_id'?'Execution ID':'Order ID',entry(x.expected),entry(x.reported),
    x.status==='matched'?badge('Matched','ok'):x.issues.map(i=>badge(issues[i]||i,'bad')).join(' ')]),'No executions in this group.')}`
 }
 function report(d,r,active){
  const preview=!r.id
  const title=preview?'Preview':'Batch #'+esc(r.id)
  const headingText=title+' · '+esc(r.trade_date)
  if(!r.summary){
   return `<section>${heading(headingText,badge(r.status,r.status==='failed'?'bad':'due'))}
    <p>${esc(r.message||'Processing in the background. Reopen this batch from the import history to check progress.')}</p>
    ${btn('batch','Check status',r.id)}</section>`
  }
  const s=r.summary
  const links=(r.case_id?btn('case','Open case #'+esc(r.case_id),r.case_id):'')+btn('download','Download JSON')
  const score=Object.entries({expected:'Paper fills',reported:'Reported fills',matched:'Matched',exceptions:'Exceptions'})
   .map(([k,label])=>`<div><small>${label}</small><strong class="${k==='exceptions'&&s[k]?'down':k==='matched'?'up':''}">${n(s[k])}</strong></div>`).join('')
  const canCommit=preview&&active&&d.can_import&&same(r.settings,d.settings)
  const commit=canCommit?`<div class="tr-commit">${btn('commit','Confirm import','','ops-primary')}
   <small>Stores a normalized report. ${d.team&&s.exceptions?'Discrepancies open an investigation. ':''}No ledger entries change.</small></div>`:
   preview?notice('Unsaved rates. Save the schedule and preview again before importing.'):''
  return `<section>${heading(headingText,actions(links))}
   ${r.replayed?'<p role="status" class="ops-success">Existing batch found. No duplicate was created.</p>':''}
   <div class="tr-score">${score}</div>
   <small>Fees checked on ${n(s.charges_checked)} paired executions. Ambiguous rows appear separately.</small>
   ${s.charges_omitted?notice(n(s.charges_omitted)+' reported rows omit charges. Their fees were not checked.'):''}
   <div id="tr-lines"></div>${commit}
   <details class="tr-details"><summary>${preview?'Preview':'Recorded'} charges · ${cash(r.charges.totals.total)} · ${esc(preset(d,r.settings))}</summary>
   ${chargeChart(r.charges)}${rateTable(r.settings)}${breakdown(r.charges)}</details></section>`
 }
 async function compare(path,d,settings,file){
  const csv_text=file.value
  if(!csv_text.trim()||new TextEncoder().encode(csv_text).byteLength>tradeLimit)throw Error('Provide a UTF-8 tradebook up to 256 KiB.')
  const {revision,version,settings_version,trade_date}=d
  let response,result
  try{
   response=await fetch(api+path,{method:'POST',cache:'no-store',credentials:'same-origin',redirect:'error',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':d.csrf,'Idempotency-Key':crypto.randomUUID()},
    body:JSON.stringify({revision,version,settings_version,trade_date,settings,csv_text})})
   result=await response.json()
  }catch{throw Error('The service did not respond. Check import history before retrying.')}
  if(!response.ok)throw Error(typeof result?.detail==='string'?result.detail:'Tradebook request failed. Check the trade date and refresh.')
  return result
 }
 window.addEventListener('pagehide',()=>{
  for(const field of document.querySelectorAll('#ops-33 [name="csv_text"], #ops-33 [type=file]'))field.value=''
 })
 function start(){
  const el=$('ops-33'),active=live()&&accessDesk.can('book'),initial=target
  let d,r,selection='all',page=0,confirmation=null,timer=null
  el.classList.add('cl','tr')
  async function run(task){
   if(!el.isConnected||el.dataset.mutating)return
   el.dataset.mutating='true'
   el.querySelector('[role=alert]')?.replaceChildren()
   try{await task()}catch(e){warn(el,e)}finally{delete el.dataset.mutating}
  }
  const field=()=>el.querySelector('[name="csv_text"]')
  const currentRates=()=>rates(el.querySelector('#tr-rates'))
  function lines(){
   el.querySelector('#tr-lines').innerHTML=comparison(r,selection,page)
  }
  function show(result,focus=true){
   clearTimeout(timer)
   r=result
   const zone=el.querySelector('#tr-report')
   zone.innerHTML=r?report(d,r,active):''
   if(r?.summary){
    page=0
    selection=r.summary.exceptions?'exception':'all'
    lines()
   }
   if(r&&focus){zone.focus({preventScroll:true});zone.scrollIntoView({block:'start'})}
  }
  async function batch(id,tries=0){
   if(!id||!el.isConnected)return
   const result=await request(api+'/batches/'+id)
   if(!el.isConnected)return
   remember(result)
   show(result,!tries)
   if(!result.summary&&result.status!=='failed'&&tries<24)poll(id,tries+1)
  }
  function poll(id,tries){
   clearTimeout(timer)
   timer=setTimeout(()=>{
    if(!el.isConnected||r?.id!==id)return
    if(el.dataset.mutating)return poll(id,tries)
    run(()=>batch(id,tries))
   },3000)
  }
  function remember(result){
   const earlier=d.history.find(h=>h.id===result.id)
   const {id,trade_date,actor,created,summary,case_id,settings_version,status}=result
   const item={id,trade_date,actor:actor||earlier?.actor,created:created||earlier?.created,
    summary,case_id,settings_version:settings_version??earlier?.settings_version??d.settings_version,status:status||'completed'}
   if(earlier)Object.assign(earlier,item)
   else d.history.unshift(item)
   el.querySelector('#tr-history').innerHTML=history(d)
  }
  function draw(data,message=''){
   if(!el.isConnected)return
   d=data
   confirmation=null
   const estimate=`<section>${heading('Estimated charges',badge(preset(d,d.settings)))}
    ${chargeChart(d.charges)}<small>NSE cash equity · ${esc(d.trade_date)} IST · ${n(d.charges.lines.length)} paper fills.
     Excludes DP charges, separate IPFT, income tax and broker extras.</small></section>`
   el.innerHTML=`<div role="alert"></div>${top(d,active)}
    ${message?`<div class="ops-success" role="status">${esc(message)}</div>`:''}
    ${active?`<div class="tr-panels">${intake(d)}${estimate}</div>`:estimate}
    ${ratePanel(d)}<div id="tr-report" tabindex="-1" aria-live="polite"></div>
    ${active?`<div id="tr-history">${history(d)}</div><section class="tr-section">${breakdown(d.charges)}</section>`:''}`
   show(d.example||null,false)
  }
  async function refresh(day){
   const data=await request(api+(day?'?trade_date='+encodeURIComponent(day):''))
   draw(data)
  }
  function invalidate(){
   confirmation=null
   el.querySelector('#tr-confirm')?.replaceChildren()
   if(r&&!r.id)show(null)
  }
  function modified(){
   invalidate()
   let changed=true
   try{changed=!same(currentRates(),d.settings)}catch{}
   el.querySelector('#tr-dirty').textContent=changed?'Preview uses draft rates. The estimate above and CSV export use saved account settings.':''
  }
  function setRates(settings){
   const form=el.querySelector('#tr-rates')
   for(const k of Object.keys(names))form.elements[k].value=display(k,settings[k])
   modified()
  }
  function review(){
   const values=currentRates()
   if(same(values,d.settings))throw Error('These rates are already saved.')
   confirmation=values
   const zone=el.querySelector('#tr-confirm')
   zone.innerHTML=`<div class="ops-review"><strong>Replace this account’s fee schedule?</strong>
    ${rateTable(values)}<p>These rates apply when comparing any trade date. Previously saved batches keep their original estimates.</p>
    ${actions(btn('save','Confirm settings','','ops-primary')+btn('cancel','Cancel'))}</div>`
   zone.scrollIntoView({block:'nearest'})
   zone.querySelector('button').focus({preventScroll:true})
  }
  async function saveRates(){
   if(!confirmation||!same(currentRates(),confirmation))return
   const {settings_version,trade_date}=d
   const next=await request(api+'/settings',{settings_version,trade_date,settings:confirmation},d.csrf)
   if(!el.isConnected)return
   const csv=field()?.value
   draw(next,'Fee settings saved. Preview again to apply the updated schedule.')
   if(csv&&field())field().value=csv
  }
  async function preview(){
   const input=field(),csv=input.value,config=currentRates()
   if(el.querySelector('#tr-day').elements.trade_date.value!==d.trade_date)throw Error('Load the selected trade date first.')
   invalidate()
   const result=await compare('/preview',d,config,input)
   if(!el.isConnected||csv!==input.value||!same(config,currentRates()))return
   show(result)
  }
  async function commit(){
   if(!r||r.id||!same(d.settings,r.settings)||!same(currentRates(),d.settings))return
   const input=field()
   input.readOnly=true
   let result
   try{result=await compare('/import',d,d.settings,input)}finally{input.readOnly=false}
   if(!el.isConnected)return
   input.value=''
   remember(result)
   show(result)
   if(!result.summary&&result.status!=='failed')poll(result.id,1)
  }
  function download(){
   const {id,trade_date,status,summary,lines,charges,settings,settings_version,case_id}=r
   const payload={id,trade_date,status,summary,lines,charges,settings,settings_version,case_id}
   save('tradebook-'+trade_date+'-'+(id||'preview')+'.json',JSON.stringify(payload,null,2),'application/json')
  }
  function fees(panel,index){
   if(panel.open)chargePage(panel,panel.closest('#tr-report')?r.charges:d.charges,index)
  }
  el.addEventListener('toggle',event=>{
   if(event.target.matches('.tr-break'))fees(event.target,0)
  },true)
  el.addEventListener('input',event=>{
   const form=event.target.form
   if(form?.id==='tr-rates')modified()
   else if(form?.id==='tr-file'||form?.id==='tr-day')invalidate()
  })
  el.addEventListener('change',event=>{
   const input=event.target
   if(active&&d.can_import&&input.type==='file'){
    invalidate()
    run(()=>fileChange(input,tradeLimit))
   }
  })
  el.addEventListener('submit',event=>{
   event.preventDefault()
   if(!active)return
   const f=event.target
   run(()=>{
    if(f.id==='tr-day')return refresh(f.elements.trade_date.value)
    if(f.id==='tr-rates'&&d.can_configure)return review()
    if(f.id==='tr-file'&&d.can_import)return preview()
   })
  })
  el.addEventListener('click',event=>{
   const b=event.target.closest('[data-tr]')
   if(!b)return
   event.stopPropagation()
   const {tr:key,id}=b.dataset
   run(()=>{
    if(key==='filter'){selection=id;page=0;lines();return}
    if(key==='fees')return fees(b.closest('.tr-break'),Number(id))
    if(key==='page'){page=Number(id);lines();return}
    if(key==='download'&&r?.summary)return download()
    if(!active)return
    if(key==='refresh')return refresh(d.trade_date)
    if(key==='csv')return save('paper-fills-'+d.trade_date+'.csv',d.csv_template,'text/csv')
    if(key==='case'&&d.team)return closeDesk.openCase(id)
    if(key==='batch')return batch(Number(id))
    if(key==='save'&&d.can_configure)return saveRates()
    if(key==='cancel')return invalidate()
    if(d.can_import||d.can_configure){
     if(key==='preset')return setRates(d.presets[id])
     if(key==='reset')return setRates(d.settings)
    }
    if(d.can_import){
     if(key==='commit')return commit()
     if(key==='clear'){field().value='';invalidate();show(null)}
    }
   })
  })
  run(async()=>{
   if(!active)return draw(sample())
   await refresh()
   if(initial)await batch(initial)
  })
 }
 return {view,start,openBatch}
})()
