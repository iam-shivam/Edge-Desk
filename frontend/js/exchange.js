'use strict'
// A missed delta, changed server session or instrument requires a fresh snapshot.
function depthFrame(previous, message) {
 if(message.type==='snapshot')return message
 if(!previous || message.type!=='delta' || previous.session!==message.session ||
    previous.symbol!==message.symbol || previous.sequence!==message.previous ||
    message.sequence!==message.previous+1)return null
 const frame={...previous,...message,type:'snapshot'}
 for(const side of ['bids','asks']){
  const byPrice=new Map(previous[side].map(r=>[r.price,r]))
  for(const row of message[side]){
   if(row.qty)byPrice.set(row.price,row)
   else byPrice.delete(row.price)
  }
  frame[side]=[...byPrice.values()].sort((a,b)=>side==='bids'?b.price-a.price:a.price-b.price)
 }
 return frame
}

// Only ten displayed prices are known. Do not count our own resting quantity.
function depthEstimate(frame,side,qty,limit){
 const buy=side==='BUY'
 let value=0,filled=0
 for(const row of buy?frame.asks:frame.bids){
  if(filled===qty || (limit && (buy?row.price>limit:row.price<limit)))break
  if(row.own)return {value,filled,own:true}
  const take=Math.min(row.qty,qty-filled)
  filled+=take
  value+=take*row.price
 }
 return {value,filled,own:false}
}

const depthDesk=(()=>{
 const api='/api/v1/paper'
 const root=()=>$('ops-36')
 const cash=ops.cash
 const plain=p=>Number.isInteger(p)?(p/100).toFixed(2):'—'
 const price=p=>Number.isInteger(p)?cash(p).slice(1):'—'
 const time=t=>t?.slice(11,19)||'—'
 let symbol='RELIANCE',frame=null,socket=null,retryTimer,watchdog,generation=0,backoff=500
 let side='BUY',edit=null,csrf='',connected=false,pending=false,uncertain=null,curve=false
 let renderedOrders=''
 const writable=()=>ops.live()&&accessDesk.can('trade')
 const running=gen=>gen===generation&&!!root()
 const view=()=>`<div id="ops-36" class="dx"><section role="status">Connecting to the simulated exchange…</section></div>`
 function shell(symbols){
  const ticket=`<form id="dx-form">
   <div class="row"><h2 id="dx-title">Paper order</h2><button type="button" id="dx-clear" hidden>Stop editing</button></div>
   <div class="dx-toggle" aria-label="Order side"><button type="button" data-side="BUY">Buy</button><button type="button" data-side="SELL">Sell</button></div>
   <div class="dx-fields">
    <label>Order type<select id="dx-kind"><option value="LIMIT">Limit</option><option value="MARKET">Market</option></select></label>
    <label>Time in force<select id="dx-tif"><option value="GTC">GTC</option><option value="IOC">IOC</option><option value="FOK">FOK</option></select></label>
    <label>Shares<input type="number" id="dx-qty" value="1" min="1" max="1000000" step="1" required></label>
    <label>Limit (₹)<input type="number" id="dx-price" step=".01" min=".01" max="1000000" required></label>
   </div>
   <small id="dx-policy"></small>
   <div class="dx-est"><div class="row"><small>Visible fill estimate</small><strong id="dx-cost"></strong></div>
    <small id="dx-estimate"></small></div>
   <button type="submit" id="dx-place" disabled>Place paper order</button>
  </form>`
  const info=`<h2>Paper exchange</h2><p>${ops.live()?'Your role has read-only access.':'This saved sample is read-only. Start <code>PaperDesk.cmd</code> for streaming and paper orders.'}</p>
    <p>Orders match at the best available price. At the same price, earlier orders fill first.</p>`
  root().innerHTML=`<div class="dx-bar row"><div class="actions">
   <select id="dx-symbol" aria-label="Depth instrument" ${symbols.length===1?'disabled':''}>${symbols.map(s=>ops.opt(s,s,s===symbol)).join('')}</select>
   <i>SIMULATED</i><span id="dx-status" role="status"></span></div>
   <div class="actions"><small id="dx-seq"></small>${ops.nav(41,'Smart routing')}${ops.nav(39,'Algo execution')}${ops.nav(37,'Replay & recovery')}${ops.nav(38,'Execution quality')}${ops.nav(14,'Paper desk →')}</div></div>
   <div class="dx-strip" id="dx-strip"></div>
   <div class="dx-layout">
    <section class="dx-market"><div class="row"><h2>Market depth</h2>
     <div class="dx-switch"><button type="button" id="dx-ladder" aria-pressed="true">Order book</button><button type="button" id="dx-curve" aria-pressed="false">Depth curve</button></div></div>
     <div id="dx-book"></div><div id="dx-balance"></div>
    </section>
    <section class="dx-ticket">${writable()?ticket:info}
     <div id="dx-funds"></div><div id="dx-alert" role="status"></div>
     <button type="button" id="dx-retry" hidden>Retry same request</button>
    </section>
   </div>
   <div class="dx-layout dx-lower">
    <section><div class="row"><h2>Exchange orders</h2><small id="dx-count"></small></div><div id="dx-orders"></div></section>
    <section><div class="row"><h2>Recent trades</h2><small>IST · aggressor side</small></div><div id="dx-tape"></div></section>
   </div>
   <p class="s">Fictional liquidity · Prices in INR · The exchange shares Paper Desk cash and holdings. Its queues are separate from single-quote orders. The paper quote remains the valuation mark.</p>`
  root().onclick=act
  root().onchange=change
  // Deep links can render before all navigation styles have settled.
  const nav=$('nav'),active=nav.querySelector('[data-tab="36"]')
  if(active){
   if(nav.scrollHeight>nav.clientHeight)nav.scrollTop=nav.scrollHeight
   if(nav.scrollWidth>nav.clientWidth)nav.scrollLeft=nav.scrollWidth
  }
  if(writable()){
   $('dx-form').onsubmit=submit
   $('dx-form').oninput=estimate
  }
  renderedOrders=''
  reset()
 }
 function ladder(){
  const max=Math.max(1,...frame.bids.concat(frame.asks).map(r=>r.qty))
  const cells=(row,bid)=>{
   if(!row)return '<span></span><span></span><span></span>'
   const q=`<span class="dx-size" style="--size:${100*row.qty/max}%">${n(row.qty)}</span>`
   const count=`<span class="dx-number">${row.orders}</span>`
   const p=`<button type="button" data-price="${row.price}" class="${bid?'up':'down'}" ${writable()?'':'disabled'}
      aria-label="${bid?'Bid':'Ask'} ${plain(row.price)}, ${row.qty} shares, ${row.own} yours" title="${row.own?row.own+' of your shares · ':''}Set limit price">${row.own?'• ':''}${price(row.price)}</button>`
   return bid?count+q+p:p+q+count
  }
  const lines=Array.from({length:10},(_,i)=>cells(frame.bids[i],true)+cells(frame.asks[i],false))
  return `<div class="dx-ladder"><small>Ords</small><small>Qty</small><small class="up">Bid ₹</small><small class="down">Ask ₹</small><small>Qty</small><small>Ords</small>${lines.join('')}</div>`
 }
 function chart(){
  const total=rows=>rows.reduce((a,r)=>a+r.qty,0)
  const max=Math.max(1,total(frame.bids),total(frame.asks))
  const plot=(rows,bid)=>{
   let size=0,x=300,p='M300 199'
   rows.forEach((r,i)=>{
    size+=r.qty
    x=300+(bid?-1:1)*(i+1)*28
    p+=` H${x} V${199-173*size/max}`
   })
   return `<path d="${p} V199 Z" fill="currentColor" opacity=".15"/><path d="${p}" stroke="currentColor" stroke-width="2" fill="none"/>`
  }
  return `<div class="dx-plot"><div class="row"><small>Cumulative shares by level</small><small>Peak ${n(max)}</small></div>
   <svg viewBox="0 0 600 223" role="img" aria-label="Cumulative bid and ask sizes, best prices in the centre">
   <path d="M20 199H580 M20 112H580 M20 26H580 M300 26V199" stroke="#345066" stroke-dasharray="4 4"/>
   <g class="up">${plot(frame.bids,true)}</g><g class="down">${plot(frame.asks,false)}</g></svg>
   <div class="row"><small>Bid 10</small><small>Best prices</small><small>Ask 10</small></div></div>`
 }
 function paint(){
  if(!root()||!frame)return
  const bid=frame.bids[0]?.price, ask=frame.asks[0]?.price, last=frame.tape[0]
  const quote=(label,value,cls='')=>`<div><small>${label}</small><strong class="${cls}">${value}</strong></div>`
  $('dx-strip').innerHTML=quote('Last trade',cash(last?.price),last?(last.side==='BUY'?'up':'down'):'')+
   quote('Best bid',cash(bid),'up')+quote('Best ask',cash(ask),'down')+quote('Spread',cash(ask-bid))+quote('Paper mark',cash(frame.anchor))
  $('dx-seq').textContent=(frame.sequence?'Seq '+n(frame.sequence)+' · ':'')+time(frame.at)+' IST'
  const focus=$('dx-book').contains(document.activeElement)?document.activeElement.dataset.price:null
  $('dx-book').innerHTML=curve?chart():ladder()
  if(focus)$('dx-book').querySelector('[data-price="'+focus+'"]')?.focus({preventScroll:true})
  const size=levels=>levels.reduce((s,l)=>s+l.qty,0)
  const b=size(frame.bids),a=size(frame.asks),bp=b+a?Math.round(100*b/(a+b)):50
  $('dx-balance').innerHTML=`<div class="row"><small class="up">${n(b)} bid · ${bp}%</small><small>Visible shares</small><small class="down">${100-bp}% · ${n(a)} ask</small></div>
    <div class="dx-meter"><div style="width:${bp}%"></div></div>
    <small>${writable()?'Select a price to set your limit. ':''}Ords = orders · • includes your shares</small>`
  $('dx-funds').innerHTML=`<div class="row"><small>Available cash</small><strong>${cash(frame.available)}</strong></div>
   <div class="row"><small>Shares available</small><strong>${n(frame.shares)}</strong></div>
   <div class="row"><small>Order limit</small><strong>${cash(frame.max_order)}</strong></div>`
  $('dx-tape').innerHTML=frame.tape.length?frame.tape.slice(0,7).map(t=>`<div class="dx-print"><small>${time(t.at)}</small><span class="${t.side==='BUY'?'up':'down'}">${t.side==='BUY'?'↑':'↓'} ${price(t.price)}</span><small>${t.order_id?'#'+t.order_id:''}</small><span>${n(t.qty)}</span></div>`).join(''):'<p>Waiting for a trade…</p>'
  orders()
  estimate()
 }
 function orders(){
  const key=[frame.revision,pending,connected,!!uncertain,frame.symbol].join('/')
  if(key===renderedOrders)return
  renderedOrders=key
  $('dx-count').textContent=frame.active.length+' open · '+frame.symbol
  const rows=[...frame.active,...frame.recent].map(o=>{
   const open=['OPEN','PARTIAL'].includes(o.status)
   const buttons=open&&writable()?`<button type="button" data-edit="${o.id}" ${locked()?'disabled':''}>Replace</button>
     <button type="button" data-cancel="${o.id}" ${locked()?'disabled':''}>Cancel</button>`:''
   return [`#${o.id} <span class="${o.side==='BUY'?'up':'down'}">${esc(o.side)}</span><br><small>${esc(o.kind)} · ${esc(o.tif)}</small>`,
    `${n(o.filled)} / ${n(o.qty)}`,price(o.price),price(o.avg_price),
    `<span title="${esc(o.reason)}">${esc(o.status)}</span>`+buttons]
  })
  $('dx-orders').innerHTML=table(['Order','Filled','Limit ₹','Avg ₹','Status'],rows,'No exchange orders for '+esc(frame.symbol)+'.')
 }
 function message(text,error=false){
  $('dx-alert').textContent=text
  $('dx-alert').className=error?'amber':'up'
 }
 function locked(){return !connected||pending||!!uncertain}
 function policy(){
  const market=$('dx-kind').value==='MARKET'
  $('dx-price').disabled=market
  $('dx-tif').options[0].disabled=market
  if(market&&$('dx-tif').value==='GTC')$('dx-tif').value='IOC'
  $('dx-policy').textContent={
   GTC:'Good till cancelled · Unfilled shares wait in the book.',
   IOC:'Immediate or cancel · Unfilled shares are cancelled.',
   FOK:'Fill or kill · All shares must fill immediately.'
  }[$('dx-tif').value]
 }
 function estimate(){
  if(!writable()||!$('dx-form'))return
  policy()
  const qty=$('dx-qty').valueAsNumber
  const limit=$('dx-price').disabled?null:Math.round($('dx-price').valueAsNumber*100)
  const valid=$('dx-form').checkValidity()
  const calc=valid?depthEstimate(frame,side,qty,limit):null
  const stale=edit&&!frame.active.some(o=>o.id===edit.id&&o.filled===edit.filled)
  const block=frame.halted?'Trading halted in Paper desk.':
   frame.loss_locked&&side==='BUY'?'Daily loss lock · Buys disabled.':
   stale?'Order changed. Stop editing and review the latest fills.':
   !connected?'Waiting for a fresh order book.':''
  $('dx-cost').textContent=calc?cash(calc.value):'—'
  $('dx-estimate').textContent=block||(!calc?'Check price and quantity.':
   calc.own?'Your shares are at a crossing price. Self-trades are blocked.':
   `${n(calc.filled)} of ${n(qty)} shares at current levels. Prices can move.`)
  $('dx-place').disabled=!!block||locked()||!valid
  $('dx-place').textContent=pending?'Submitting…':edit?'Replace order #'+edit.id:side==='BUY'?'Place buy order':'Place sell order'
  $('dx-place').className=side==='BUY'?'dx-buy':'dx-sell'
  $('dx-symbol').disabled=pending||!!uncertain
  $('dx-retry').hidden=!uncertain
  $('dx-retry').disabled=pending||!connected
  for(const b of root().querySelectorAll('[data-side]')){
   b.disabled=!!edit||pending
   b.setAttribute('aria-pressed',String(b.dataset.side===side))
  }
 }
 function reset(order=null){
  edit=order
  if(!writable())return
  side=order?.side||'BUY'
  $('dx-title').textContent=edit?'Replace #'+edit.id:'Paper order'
  $('dx-clear').hidden=!order
  $('dx-kind').value='LIMIT'
  $('dx-tif').value='GTC'
  $('dx-qty').value=order?.remaining||1
  $('dx-price').value=plain(order?.price||frame.asks[0]?.price||frame.anchor)
  estimate()
 }
 function change(e){
  if(e.target.id==='dx-symbol'&&!pending&&!uncertain){
   symbol=e.target.value
   start()
  }
 }
 function act(e){
  const b=e.target.closest('button')
  if(b?.dataset.tab)executionDesk.select(symbol)
  if(b?.dataset.tab==='39')algorithmDesk.select(symbol)
  if(b?.dataset.tab==='41')routingDesk.select(symbol)
  if(!b||b.dataset.tab||b.type==='submit')return
  e.stopPropagation()
  if(b.id==='dx-curve'||b.id==='dx-ladder'){
   curve=b.id==='dx-curve'
   $('dx-curve').setAttribute('aria-pressed',String(curve))
   $('dx-ladder').setAttribute('aria-pressed',String(!curve))
   paint()
   return
  }
  if(!writable()||pending)return
  if(b.id==='dx-retry'&&uncertain&&connected)return send(uncertain)
  if(b.id==='dx-clear'){reset();message('');return}
  if(b.dataset.side&&!edit){
   side=b.dataset.side
   if(!$('dx-price').disabled)$('dx-price').value=plain((side==='BUY'?frame.asks:frame.bids)[0]?.price||frame.anchor)
  }
  if(b.dataset.price){
   $('dx-kind').value='LIMIT'
   $('dx-price').value=plain(Number(b.dataset.price))
  }
  if(b.dataset.edit&&!locked()){
   const order=frame.active.find(o=>o.id===Number(b.dataset.edit))
   if(!order)return
   reset(order)
   message('Enter a new remaining quantity. Replacement loses queue priority.')
   $('dx-qty').focus()
  }
  if(b.dataset.cancel&&!locked()){
   return send({url:'/cancel',body:{order_id:Number(b.dataset.cancel)},key:crypto.randomUUID()})
  }
  estimate()
 }
 function submit(e){
  e.preventDefault()
  if(!writable()||locked()||$('dx-place').disabled)return
  const body={symbol,side,kind:$('dx-kind').value,qty:$('dx-qty').valueAsNumber,tif:$('dx-tif').value}
  if(body.kind==='LIMIT')body.price=Math.round($('dx-price').valueAsNumber*100)
  if(edit)Object.assign(body,{replace_id:edit.id,expected_filled:edit.filled})
  send({url:'/exchange',body,key:crypto.randomUUID()})
 }
 async function send(intent){
  const gen=generation
  pending=true
  uncertain=intent
  estimate()
  orders()
  message('')
  try{
   const response=await fetch(api+intent.url,{method:'POST',cache:'no-store',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':csrf,'Idempotency-Key':intent.key},
    body:JSON.stringify(intent.body)})
   const result=await response.json()
   if(response.status>=500)throw Error()
   if(uncertain===intent)uncertain=null
   if(!running(gen))return
   if(!response.ok)return message(result.detail||'Order declined.',true)
   if(result.frame&&result.frame.session===frame.session&&result.frame.sequence>frame.sequence){
    frame=result.frame
    paint()
   }
   message((result.replayed?'Already recorded · ':'')+result.receipt.message)
   if(edit)reset()
  }catch{
   if(running(gen))message('No confirmation. Retry the original request to check it safely.',true)
  }finally{
   pending=false
   if(root()&&$('dx-form')){estimate();orders()}
  }
 }
 function status(ready,label){
  connected=ready
  $('dx-status').className=ready?'up':'amber'
  $('dx-status').textContent=label
  estimate()
  orders()
 }
 function connect(gen){
  if(!running(gen))return
  const url=new URL(accessDesk.prefix+'/ws/v1/depth',location.href)
  url.protocol=location.protocol==='https:'?'wss:':'ws:'
  url.searchParams.set('symbol',symbol)
  const ws=socket=new WebSocket(url)
  const valid=()=>running(gen)&&ws===socket
  const arm=()=>{
   clearTimeout(watchdog)
   watchdog=setTimeout(()=>{if(valid()){status(false,'Feed stalled');ws.close()}},8000)
  }
  arm()
  ws.onmessage=e=>{
   if(!valid())return
   let m
   try{m=JSON.parse(e.data)}catch{ws.close();return}
   if(m.symbol!==symbol)return ws.close()
   arm()
   if(m.type==='delta'&&m.session===frame.session&&m.sequence<=frame.sequence)return
   const next=depthFrame(frame,m)
   if(!next){status(false,'Refreshing depth');ws.close();return}
   frame=next
   backoff=500
   if(!connected)status(true,'Streaming')
   paint()
  }
  ws.onclose=e=>{
   if(!valid())return
   clearTimeout(watchdog)
   if(e.code===1008){
    status(false,'Access expired · Refresh to sign in')
    // Do not leave the previous principal's balance or orders visible.
    if(accessDesk.team()){
     stop()
     root().innerHTML=notice('Access expired. Refresh the page to sign in.')
    }
    return
   }
   status(false,'Reconnecting…')
   retryTimer=setTimeout(()=>connect(gen),backoff)
   backoff=Math.min(10000,backoff*2)
  }
 }
 function stop(){
  generation++
  clearTimeout(retryTimer)
  clearTimeout(watchdog)
  if(socket)socket.close()
  socket=null
  connected=false
  frame=null
 }
 async function start(){
  stop()
  const gen=generation
  root().innerHTML='<section role="status">Loading market depth…</section>'
  if(!ops.live()){
   if(!D.depthExample){root().innerHTML=ops.launch();return}
   frame=D.depthExample
   symbol=frame.symbol
   shell([symbol])
   status(false,'Saved sample')
   paint()
   return
  }
  try{
   const result=await ops.request(api+'/depth?symbol='+encodeURIComponent(symbol))
   if(!running(gen))return
   csrf=result.csrf
   frame=result.frame
   shell(result.symbols)
   status(false,'Connecting…')
   if(uncertain)message('Check the previous submission by retrying its original request.',true)
   paint()
   connect(gen)
  }catch(error){
   if(running(gen))root().innerHTML=box('Simulated exchange',notice(esc(error.message))+
    '<p>Run <code>python -B paper_api.py --source demo</code> to enable the simulated exchange.</p>'+ops.nav(36,'Try again'))
  }
 }
 return {view,start,stop,select:s=>{if(!pending&&!uncertain)symbol=s}}
})()
