'use strict'
const paperDesk=(()=>{

// Paper orders are separate from the legacy scanner's paper-signal log.
const base='/api/v1/paper'
const limits={max_order:'Per order',max_symbol:'Per stock',max_gross:'Gross exposure',daily_loss:'Daily loss'}
const ui={
 data:null,reading:false,posting:false,stale:false,missing:false,checked:0,
 failure:'',message:'',retry:null,edit:false,draft:{},filter:null,audit:null,checking:false,
 order:{symbol:'',side:'BUY',kind:'MARKET',qty:'1',price:''},
 tick:{symbol:'',price:'',volume:'100'}
}
const show=()=>{if(tab===14)render()}
const locked=()=>window.SNAPSHOT||ui.stale||ui.posting||ui.retry
const disable=predicate=>predicate?' disabled':''
const inr=p=>Number.isSafeInteger(p)?(p<0?'−':'')+'₹'+(Math.abs(p)/100).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}):'—'
const signed=x=>`<span class="${x<0?'down':x>0?'up':''}">${x>0?'+':''}${inr(x)}</span>`
const decimal=p=>Number.isSafeInteger(p)?(p/100).toFixed(2):''
const options=(values,selected)=>values.map(x=>`<option value="${esc(x)}"${selected===x?' selected':''}>${esc(x)}</option>`).join('')
const symbols=a=>Object.keys(a.quotes)
const stamp=t=>t?dt(t)+' IST':'—'
const active=o=>o.status==='OPEN'||o.status==='PARTIAL'

// Read decimal strings to preserve paise exactly, including trailing zeroes.
function paise(value){
 const raw=String(value).trim()
 if(!/^(?:\d+(?:\.\d{0,2})?|\.\d{1,2})$/.test(raw))throw Error('Use rupees with up to two decimal places.')
 const [rupees,part='']=raw.split('.')
 return units(rupees+part.padEnd(2,'0'))
}
function units(value){
 const parsed=Number(value)
 if(!/^\d+$/.test(value)||!Number.isSafeInteger(parsed)||parsed<1)throw Error('Use a positive amount within the supported range.')
 return parsed
}
function orderEstimate(a){
 try{
  const o=ui.order
  const value=(o.kind==='MARKET'?a.quotes[o.symbol].price:paise(o.price))*units(o.qty)
  return Number.isSafeInteger(value)?value:0
 }catch{return 0}
}
function blocked(a){
 const q=a.quotes[ui.order.symbol]
 return locked()||a.halted||!a.integrity.ok||!q||q.fresh===false||(a.summary.loss_locked&&ui.order.side==='BUY')
}
function initSymbols(a){
 const names=symbols(a)
 if(!names.includes(ui.order.symbol))ui.order.symbol=names[0]||''
 if(!names.includes(ui.tick.symbol)){
  ui.tick.symbol=ui.order.symbol
  ui.tick.price=decimal(a.quotes[ui.tick.symbol]?.price)
 }
}
function field(id,name,value,integer=false,disabled=false){
 const step=integer?'1':'0.01',max=name in limits?'10000000':'1000000'
 return `<input type="number" id="${id}" name="${name}" value="${esc(value)}" required min="${step}" max="${max}" step="${step}" inputmode="${integer?'numeric':'decimal'}" autocomplete="off"${disable(disabled)}>`
}
function launch(){
 return box('Open the paper trading service',`<p>${window.SNAPSHOT?'This saved report is read-only.':'The current dashboard cannot reach the paper trading API.'}</p>
  <p>Start <code>PaperDesk.cmd</code> in the project folder, then open the local dashboard it serves. A paper account lets you test orders, cancellations and risk limits using simulated funds.</p>
  ${window.SNAPSHOT?'':'<button type="button" data-pd-click="refresh">Check again</button>'}`)
}
function status(){
 const hint=ui.posting?'Submitting simulation…':ui.failure||ui.message
 return `<div id="pd-status" role="status" aria-live="polite" class="${ui.failure?'amber':'up'}">${esc(hint)}</div>
  ${ui.retry&&!ui.posting?`<div class="actions pd-retry"><button type="button" data-pd-click="retry"${disable(ui.stale)}>Retry same request</button><button type="button" data-pd-click="dismiss">Dismiss after checking history</button></div>`:''}`
}
function banner(d){
 const a=d.account
 const storage=d.storage==='postgresql'?'PostgreSQL':'SQLite'
 const feed=d.feed==='simulated'?'Simulated quotes':'Scanner · '+esc(d.source||'completed bars')
 const badge=window.SNAPSHOT?'Fictional preview':ui.stale?'Disconnected':a.halted?'Halted':a.summary.loss_locked?'Buy lock':'Paper only'
 const notices=[]
 if(window.SNAPSHOT)notices.push('This is a fictional, read-only account. Start <code>PaperDesk.cmd</code> to try orders in the local dashboard.')
 if(ui.stale)notices.push('The paper service is unavailable. Balances are frozen and controls are disabled.')
 if(d.feed==='scanner'&&!symbols(a).length)notices.push('Waiting for fresh completed scanner bars. Orders unlock when a recent price is available.')
 if(!a.integrity.ok)notices.push('Ledger verification failed. '+a.integrity.errors.map(esc).join(' · '))
 if(a.halted)notices.push('Trading is halted. Open orders were cancelled. Resume to enter new orders.')
 if(a.summary.loss_locked)notices.push('Daily loss limit reached. New buys are locked until the next IST day. You can still reduce positions while trading is enabled.')
 return `<div class="row pd-bar"><div class="actions"><i>${badge}</i><span>${feed}</span>
  <small>${window.SNAPSHOT?'Saved example':storage} · revision ${n(d.revision)} · ${stamp(d.as_of)}</small></div>
  ${window.SNAPSHOT||!accessDesk.can(a.halted?'resume':'halt')?'':`<button type="button" data-pd-click="halt" class="${a.halted?'active':'pd-danger'}" id="pd-halt" title="Halting cancels every open paper order"${disable(locked())}>${a.halted?'Resume trading':'Halt &amp; cancel all'}</button>`}</div>
  ${notices.map(notice).join('')}${status()}`
}
function balances(a){
 const s=a.summary
 return tiles([
  tile('EQUITY',inr(s.equity),'Cash '+inr(s.cash)),
  tile('AVAILABLE CASH',inr(s.available),'Reserved '+inr(s.reserved)),
  tile('DAY P&L',signed(s.day_pnl),esc(s.day)+' · IST'),
  tile('MARKET VALUE',inr(s.market_value),'Open P&L '+signed(s.unrealized))
 ])
}
function quoteText(q){
 return q?`<b>${inr(q.price)}</b> <small>${stamp(q.at)} · ${n(q.volume)} shares remaining</small>${q.fresh===false?'<small class="amber">Stale price · orders disabled</small>':''}`:'Awaiting a quote'
}
function ticket(a){
 const o=ui.order,q=a.quotes[o.symbol],estimate=orderEstimate(a)
 const kindLabel=o.kind==='STOP'?'Trigger ₹':'Limit ₹'
 return `<section><div class="row"><h2>Paper order</h2><small>Long only · no broker orders</small></div>
  <form id="pd-order" data-pd-form="order">
   <div class="pd-fields">
    <label>Stock<select name="symbol" id="pd-symbol" required>${options(symbols(a),o.symbol)}</select></label>
    <label>Side<select id="pd-side" name="side">${options(['BUY','SELL'],o.side)}</select></label>
   </div>
   <div class="pd-quote" id="pd-quote">${quoteText(q)}</div>
   <div class="pd-fields pd-three">
    <label>Order type<select name="kind" id="pd-kind">${options(['MARKET','LIMIT','STOP'],o.kind)}</select></label>
    <label>Shares${field('pd-qty','qty',o.qty,true)}</label>
    <label id="pd-price-wrap"${o.kind==='MARKET'?' hidden':''}><span id="pd-price-label">${kindLabel}</span>${field('pd-price','price',o.price,false,o.kind==='MARKET')}</label>
   </div>
   <div class="row pd-submit">
    <div><small>Estimated value</small><strong id="pd-est">${estimate?inr(estimate):'—'}</strong></div>
    <button id="pd-place" class="pd-primary" type="submit"${disable(blocked(a))}>Place paper order</button>
   </div>
   <small>Fills depend on the available quote and volume. Stops become market orders when triggered.</small>
  </form></section>`
}
function risk(a){
 const used={}
 for(const p of a.positions)used[p.symbol]=p.market_value
 for(const o of a.orders)if(active(o)&&o.side==='BUY')used[o.symbol]=(used[o.symbol]||0)+o.reserved
 const exposure=Math.max(0,...Object.values(used))
 const gross=a.summary.market_value+a.summary.reserved
 const day=Math.max(0,-a.summary.day_pnl)
 const estimate=orderEstimate(a)
 const meter=(label,name,amount,max)=>`<div class="pd-meter"><div class="row"><span>${label}</span><small><span id="pd-value-${name}">${inr(amount)}</span> / ${inr(max)}</small></div><progress aria-label="${label}" id="pd-progress-${name}" value="${Math.min(max,amount)}" max="${max}" class="${amount>=max?'pd-warn':''}"></progress></div>`
 const editor=ui.edit&&!window.SNAPSHOT
 const cap=a.limits
 const toolbar=window.SNAPSHOT||!accessDesk.can('risk')?'':`<button id="pd-edit" type="button" data-pd-click="edit"${disable(locked())}>${editor?'Discard changes':'Edit limits'}</button>`
 const body=editor?`<form id="pd-limits" data-pd-form="limits"><div class="pd-fields">
  ${arr(limits).map(([key,label])=>`<label>${label} ₹${field('pd-'+key,key,ui.draft[key])}</label>`).join('')}</div>
  <div class="row pd-submit"><small>${accessDesk.team()?'A second reviewer must approve this change.':'All limits apply to this account.'}</small><button type="submit" id="pd-save" class="pd-primary"${disable(locked())}>${accessDesk.team()?'Request limits':'Save limits'}</button></div></form>`:
  `<div class="pd-meters">${window.SNAPSHOT?`<div class="row"><span>Per order</span><small>${inr(cap.max_order)}</small></div>`:meter('Ticket estimate','order',estimate,cap.max_order)}
  ${meter('Largest stock','stock',exposure,cap.max_symbol)}${meter('Gross exposure','gross',gross,cap.max_gross)}${meter('Day loss','loss',day,cap.daily_loss)}</div>
  <small>Exposure includes open buy reservations. Day loss includes unrealized P&amp;L.</small>`
 return `<section><div class="row"><h2>Risk controls</h2>${toolbar}</div>${body}</section>`
}
function quotes(a){
 return box('Paper quotes',table(['Stock','Price','Shares left','Updated IST'],arr(a.quotes).map(([symbol,q])=>[esc(symbol),inr(q.price),n(q.volume),dt(q.at)+(q.fresh===false?' · <span class="amber">Stale</span>':'')]),'Waiting for prices.'))
}
function simulator(a){
 const t=ui.tick
 return `<section class="pd-sim"><h2>Simulate a quote</h2>
  <form id="pd-tick" data-pd-form="tick" class="pd-fields">
   <label>Stock<select id="pd-tick-symbol" name="symbol" required>${options(symbols(a),t.symbol)}</select></label>
   <label>Price ₹${field('pd-tick-price','price',t.price)}</label>
   <label>Volume in shares${field('pd-volume','volume',t.volume,true)}</label>
   <button type="submit" id="pd-send-tick"${disable(locked())}>Apply quote</button>
  </form><small>Each quote supplies new fill volume. Try a small volume to test partial fills. Price changes also affect open positions.</small></section>`
}

function orderBook(a){
 const rows=a.orders.map(o=>{
  const tint=o.status==='FILLED'?'up':active(o)?'amber':'muted'
  const state=`<span class="${tint}">${esc(o.status)}</span>${o.triggered?' · triggered':''}${o.venue==='depth'?' · '+(o.venue_id?'Venue '+esc(o.venue_id):'Depth')+' '+esc(o.tif):''}${o.parent_id?' · Parent #'+o.parent_id:o.venue==='algo'?' · '+esc(o.strategy)+(o.paused?' paused':' parent'):o.venue==='route'?' · Routed '+esc(o.policy):''}`
  const cancel=!window.SNAPSHOT&&accessDesk.can('trade')&&active(o)?`<button type="button" class="pd-danger" data-pd-click="cancel" data-pd-cancel="${o.id}" aria-label="Cancel order ${o.id}"${disable(locked())}>Cancel</button>`:''
  const link=`<button type="button" data-pd-click="journal" data-pd-id="${o.id}" title="View ledger entries for this order">#${o.id}</button>`
  return [link,esc(o.symbol),`<span class="${o.side==='BUY'?'up':'down'}">${esc(o.side)}</span> ${esc(o.kind)}`,
   state+(o.reason?`<br><small>${esc(o.reason)}</small>`:''),cancel,`${n(o.filled)} / ${n(o.qty)}`,
   inr(o.price),inr(o.avg_price),inr(o.reserved),dt(o.updated)]
 })
 return `<section id="pd-orders"><div class="row"><h2>Orders</h2><small>${n(a.summary.open_orders)} open · select an order number for its ledger</small></div>
  ${table(['ID','Stock','Instruction','Status','','Filled / total','Limit or stop','Avg. fill','Cash held','Updated IST'],rows,'No paper orders submitted.')}</section>`
}
function holdings(a){
 const rows=a.positions.map(p=>[esc(p.symbol),n(p.qty),n(p.available),n(p.reserved),inr(p.avg_price),inr(p.price),inr(p.market_value),signed(p.unrealized)])
 return `<section id="pd-positions"><div class="row"><h2>Positions</h2><small>Cost ${inr(a.summary.cost)} · Realized P&amp;L ${signed(a.summary.realized)}</small></div>
  ${table(['Stock','Shares','Available','Held for sale','Avg. cost','Mark','Market value','Open P&L'],rows,'No shares held in this account.')}</section>`
}
function ledger(a){
 const entries=ui.filter?a.journal.filter(j=>j.order_id===ui.filter):a.journal
 const rows=entries.map(j=>['#'+n(j.id),dt(j.at),j.order_id?'#'+n(j.order_id):'—',esc(j.symbol),esc(j.memo),esc(j.debit),esc(j.credit),inr(j.amount)])
 const clear=ui.filter?`<button type="button" data-pd-click="unfilter">Order #${ui.filter} ×</button>`:''
 const verify=window.SNAPSHOT?'':`<button type="button" id="pd-reconcile" data-pd-click="reconcile"${disable(ui.checking||ui.stale||ui.posting)}>${ui.checking?'Replaying…':'Reconcile account'}</button>`
 const outcome=ui.audit?`<p id="pd-audit" role="status" class="${ui.audit.ok?'up':'amber'}">${esc(ui.audit.message)}</p>`:''
 return `<section id="pd-journal"><div class="row"><div class="actions"><h2>Double-entry ledger</h2>${clear}</div>
  <div class="actions"><small>${n(rows.length)} entries · <span class="${a.integrity.ok?'up':'down'}">${a.integrity.ok?'Balances verified':'Check balances'}</span></small>${verify}</div></div>${outcome}
  ${table(['Entry','Time IST','Order','Stock','Memo','Debit','Credit','Amount'],rows,'No matching ledger entries.')}</section>`
}
function view(){
 const d=window.SNAPSHOT?D.paperExample:ui.data
 if(!d?.account)return window.SNAPSHOT||ui.missing||ui.stale?launch():notice('Loading the paper account…')
 const a=d.account
 initSymbols(a)
 const writable=!window.SNAPSHOT&&accessDesk.can('trade')
 const manual=writable&&d.feed==='simulated'
 const review=!window.SNAPSHOT&&accessDesk.can('risk')&&document.body.dataset.paperDesk&&a.positions.length?
  '<div class="actions"><button data-risk-paper>Review holdings in Portfolio risk →</button><button data-tab="21">Review settlement →</button></div><br>':''
 const depth=d.feed==='simulated'?'<div class="row dx-link"><span>Simulated exchange · Price-time matching on a shared paper balance</span><button data-tab="36">Market depth →</button></div>':''
 return `<div class="pd">${banner(d)}${balances(a)}${depth}${review}<div class="half">${writable?ticket(a):quotes(a)}${risk(a)}</div>
  ${manual?simulator(a):''}${orderBook(a)}${holdings(a)}${ledger(a)}
  ${writable?quotes(a):''}</div>`
}
function syncEstimate(a){
 const value=orderEstimate(a), cap=a.limits.max_order
 $('pd-est').textContent=value?inr(value):'—'
 $('pd-place').disabled=!!blocked(a)
 const meter=$('pd-progress-order')
 if(meter){
  meter.value=Math.min(value,cap)
  meter.classList.toggle('pd-warn',value>=cap)
  $('pd-value-order').textContent=inr(value)
 }
}
function editInput(e){
 const field=e.target
 const name=field.form?.dataset.pdForm
 if(!name||!ui.data||tab!==14)return
 const a=ui.data.account
 const draft=name==='limits'?ui.draft:ui[name]
 draft[field.name]=field.value
 if(name==='order'){
  if(field.name==='kind'){
   const market=field.value==='MARKET'
   $('pd-price-wrap').hidden=market
   $('pd-price').disabled=market
   $('pd-price-label').textContent=field.value==='STOP'?'Trigger ₹':'Limit ₹'
   if(!market&&!draft.price)$('pd-price').value=draft.price=decimal(a.quotes[draft.symbol]?.price)
  }
  if(field.name==='symbol'){
   const q=a.quotes[field.value]
   $('pd-quote').innerHTML=quoteText(q)
   $('pd-price').value=draft.price=decimal(q?.price)
   if($('pd-tick-symbol')){
    $('pd-tick-symbol').value=ui.tick.symbol=field.value
    $('pd-tick-price').value=ui.tick.price=decimal(q?.price)
   }
  }
  syncEstimate(a)
 }
 if(name==='tick'&&field.name==='symbol')$('pd-tick-price').value=draft.price=decimal(a.quotes[field.value]?.price)
}
function requestBody(form,action){
 const raw=Object.fromEntries(new FormData(form))
 if(action==='order'){
  const body={symbol:raw.symbol,side:raw.side,kind:raw.kind,qty:units(raw.qty)}
  if(body.kind!=='MARKET')body.price=paise(raw.price)
  return body
 }
 if(action==='tick')return {symbol:raw.symbol,price:paise(raw.price),volume:units(raw.volume)}
 if(action==='limits')return Object.fromEntries(Object.keys(limits).map(k=>[k,paise(raw[k])]))
 throw Error('Unknown form.')
}

async function read(url,options={}){
 const controller=new AbortController()
 const timeout=setTimeout(()=>controller.abort(),12000)
 try{
  const r=await fetch(url,{cache:'no-store',signal:controller.signal,...options})
  const json=await r.json().catch(()=>null)
  return {status:r.status,ok:r.ok,data:json}
 }finally{clearTimeout(timeout)}
}
function validate(d){
 if(!d?.account?.summary||d.mode!=='paper'||!d.csrf)throw Error('Expected a paper account.')
}
function editing(){
 return !!document.activeElement?.closest('.pd form')
}
async function refresh(force=false){
 if(window.SNAPSHOT||tab!==14||ui.reading||ui.posting)return
 if(!force&&(ui.missing||editing()||Date.now()-ui.checked<1000))return
 ui.checked=Date.now()
 ui.reading=true
 const old=ui.data
 try{
  const {status,ok,data}=await read(base)
  if(ui.posting||old!==ui.data)return
  ui.missing=status===404
  if(!ok)throw Error()
  validate(data)
  const redraw=ui.stale||!old||old.revision!==data.revision||old.csrf!==data.csrf||
   old.account.summary.day!==data.account.summary.day||
   symbols(data.account).some(s=>old.account.quotes[s]?.fresh!==data.account.quotes[s].fresh)
  ui.data=data
  ui.stale=false
  if(redraw&&!editing())show()
 }catch{
  if(!ui.posting&&old===ui.data){
   ui.stale=true
   show()
  }
 }finally{ui.reading=false}
}
async function reconcile(){
 if(ui.checking||!ui.data||ui.stale)return
 ui.audit=null
 ui.checking=true
 show()
 try{
  const {ok,data}=await read(base+'/reconcile',{headers:{'X-Edge-CSRF':ui.data.csrf}})
  if(!ok||typeof data?.ok!=='boolean')throw Error()
  const message=data.ok?`Reconciled revision ${n(data.revision)} · ${n(data.decisions)} decisions replayed · ${n(data.postings)} postings matched.`:
   'Reconciliation failed. '+data.errors.join(' · ')
  ui.audit={ok:data.ok,message}
 }catch{
  ui.audit={ok:false,message:'Could not verify the ledger. Check the paper service and retry.'}
 }finally{
  ui.checking=false
  show()
 }
}
function reportFailure(message){
 ui.message=''
 ui.failure=message
 show()
}
async function send(action,body,retryKey){
 if(window.SNAPSHOT||ui.posting||ui.stale||!ui.data||(ui.retry&&!retryKey))return
 if(action==='limits'&&accessDesk.team()){
  ui.posting=true
  try{await accessDesk.propose('limits',body,ui.data.revision);ui.edit=false}
  catch(error){reportFailure(error.message)}
  finally{ui.posting=false;show()}
  return
 }
 const key=retryKey||crypto.randomUUID()
 ui.posting=true
 ui.failure=ui.message=''
 show()
 try{
  const {ok,status,data}=await read(base+'/'+action,{method:'POST',headers:{
   'Content-Type':'application/json','X-Edge-CSRF':ui.data.csrf,'Idempotency-Key':key
  },body:JSON.stringify(body)})
  if(!ok){
   if(status>=500||status===408)throw Error()
   ui.failure=typeof data?.detail==='string'?data.detail:'Request rejected. Check values and limits.'
   if(status===403)ui.stale=true
  }else{
   validate(data)
   ui.retry=null
   ui.data=data
   if(data.accepted===false)ui.failure=data.receipt?.message||'Paper request declined.'
   else ui.message=data.receipt?.message||'Simulation updated.'
   if(action==='limits'&&data.accepted!==false)ui.edit=false
   if(action==='order')ui.filter=null
  }
 }catch{
  // If the connection died after a commit, replay the exact intent and key.
  ui.retry={action,body,key}
  ui.failure='No confirmation received. Check the ledger or retry using the same request key.'
 }finally{
  ui.posting=false
  ui.checked=0
  show()
  if(ui.retry||ui.stale)refresh(true)
 }
}
function submit(e){
 const form=e.target
 const action=form.dataset.pdForm
 if(!action)return
 e.preventDefault()
 if(tab!==14||locked())return
 try{send(action,requestBody(form,action))}
 catch(error){reportFailure(error.message)}
}
function click(e){
 const button=e.target.closest('button[data-pd-click]')
 if(!button||tab!==14)return
 e.preventDefault()
 e.stopPropagation()
 const what=button.dataset.pdClick
 if(what==='journal'||what==='unfilter'){
  ui.filter=what==='journal'?Number(button.dataset.pdId):null
  show()
  $('pd-journal')?.scrollIntoView({block:'nearest'})
  return
 }
 if(window.SNAPSHOT||ui.posting)return
 if(what==='refresh')return refresh(true)
 if(what==='reconcile')return reconcile()
 if(what==='dismiss'){
  ui.retry=null
  ui.failure=''
  show()
  return
 }
 if(what==='retry'&&ui.retry)return send(ui.retry.action,ui.retry.body,ui.retry.key)
 if(locked()||!ui.data)return
 const a=ui.data.account
 if(what==='edit'){
  ui.edit=!ui.edit
  ui.draft=Object.fromEntries(arr(a.limits).map(([k,v])=>[k,decimal(v)]))
  show()
 }
 if(what==='halt')send('halt',{enabled:!a.halted})
 if(what==='cancel')send('cancel',{order_id:Number(button.dataset.pdCancel)})
}
document.addEventListener('input',editInput)
document.addEventListener('change',editInput)
document.addEventListener('click',click,true)
document.addEventListener('submit',submit)
return {view,refresh}
})()
function tradingView(){return paperDesk.view()}
function tradingRefresh(){return paperDesk.refresh()}
