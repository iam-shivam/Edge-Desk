'use strict'
// Full, ordered venue snapshots are distinct from the single-book depth stream.
const routingDesk=(()=>{
 const api='/api/v1/paper/routing',root=()=>$('ops-41')
 const live=()=>ops.live(),cash=ops.cash,trade=()=>live()&&accessDesk.can('trade')
 const status={OPEN:'Online',OFFLINE:'Offline',STALE:'Stale',ACK_LOSS:'Lost ACK'}
 const modes={OPEN:'Online',OFFLINE:'Outage',STALE:'Freeze quotes',ACK_LOSS:'Lose ACK'}
 const icon=v=>`<b class="rt-pin rt-${v}">${v}</b>`
 const time=x=>esc(x?.slice(11,23).split('+')[0])
 const btn=(id,label,cls='')=>`<button type="button" class="${cls}" data-rt="${id}">${label}</button>`
 const opt=(items,selected)=>Object.entries(items).map(([k,v])=>ops.opt(k,v,k===selected)).join('')
 const price=v=>Number.isFinite(v)?cash(v):'—'
 let symbol='RELIANCE',token,frame,selected,ws,timer,gen=0,busy=false,connected=false,preview,requestId=0
 let venue='A',playGen=0,uncertain=null
 const valid=g=>g===gen&&tab===41&&root()?.isConnected
 function stop(){gen++;playGen++;requestId++;clearTimeout(timer);if(ws)ws.close();ws=null;connected=false}
 function select(s){if(!uncertain&&symbol!==s){symbol=s;selected=null}}
 function view(){return '<div id="ops-41" class="xr rt"><section role="status">Opening the simulated venues…</section></div>'}
 function header(v){
  return `<section class="rt-venue"><div class="row"><div class="actions">${icon(v.venue)} <strong>Venue ${v.venue}</strong>
   <small id="rt-state-${v.venue}"></small></div>
   ${live()&&accessDesk.can('risk')?`<select aria-label="Venue ${v.venue} mode" data-mode="${v.venue}">${opt(modes,v.mode)}</select>`:''}</div>
   <div id="rt-quote-${v.venue}"></div>
   <div class="rt-terms"><small>Tick ${cash(v.tick)}</small><small>${n(v.fee_ppm/100)} bp</small><small>${n(v.latency_ms)} ms</small><small>${v.fill_pct}% fill*</small></div></section>`
 }
 function venueCard(v){
  const state=$('rt-state-'+v.venue)
  state.textContent=status[v.status]
  state.className=v.status==='OPEN'?'up':v.eligible?'rt-warn':'down'
  const control=root().querySelector('[data-mode="'+v.venue+'"]')
  if(control&&document.activeElement!==control&&!busy)control.value=v.mode
  const touch=(r,side)=>`<div><small>${side} · ${r?.qty||0} sh</small><b class="${side==='Bid'?'up':'down'}">${price(r?.price)}</b></div>`
  $('rt-quote-'+v.venue).innerHTML=`<div class="rt-touch ${!v.eligible?'muted':''}">${touch(v.bids[0],'Bid')}${touch(v.asks[0],'Ask')}</div>`
 }
 function ladder(book){
  const peak=Math.max(1,...book.bids.concat(book.asks).map(l=>l.qty))
  const cell=(l,buy)=>{
   if(!l)return '<span></span><span></span>'
   const qty=`<span class="rt-size ${buy?'bid':'ask'}" style="--pct:${100*l.qty/peak}%">${l.venues?Object.keys(l.venues).map(icon).join(''):''} ${n(l.qty)}</span>`
   const px=`<b class="${buy?'up':'down'}">${price(l.price)}</b>`
   return buy?qty+px:px+qty
  }
  return `<div class="rt-book"><small>Bid size</small><small>Bid</small><small>Ask</small><small>Ask size</small>
   ${Array.from({length:Math.min(8,Math.max(book.bids.length,book.asks.length))},(_,i)=>cell(book.bids[i],true)+cell(book.asks[i],false)).join('')}</div>
   ${!book.bids.length&&!book.asks.length?notice('No eligible quotes. Check venue modes and the feed.'):''}`
 }
 function ticket(){
  const f=frame
  return `<div class="row"><h2>Route an order</h2><small>${esc(symbol)} · Limit IOC</small></div>
   <form id="rt-form"><fieldset ${!live()?'disabled':''}>
   <label>Side<select name="side">${opt({BUY:'Buy',SELL:'Sell'},'BUY')}</select></label>
   ${ops.input('Shares','qty',Math.max(1,Math.min(12,Math.floor(f.max_order/(f.anchor+50)))),1,1000000)}
   ${ops.input('Limit ₹','limit',(Math.min(f.anchor+50,100000000)/100).toFixed(2),.01,1000000,.01)}
   <label>Priority<select name="policy">${opt({COST:'Lowest cost',BALANCED:'Balanced',SPEED:'Fastest venue',LIQUIDITY:'Liquidity aware'},'COST')}</select></label>
   </fieldset><div id="rt-budget"></div>
   ${live()?`<div class="actions"><button id="rt-preview" type="submit">Preview split</button>
    ${trade()?btn('send','Route paper order','xr-accent'):'<small>Read-only role</small>'}</div>`:''}
   </form><div id="rt-preview-body"></div>`
 }
 function allocation(plan){
  const qty=plan.routed+plan.remainder
  return `<div class="rt-strip">${plan.legs.map(l=>`<span class="rt-${l.venue}" style="width:${100*l.qty/qty}%"></span>`).join('')}</div>
   ${plan.legs.map(l=>`<div class="row rt-allocation"><span>${icon(l.venue)} ${n(l.qty)} sh · ${price(l.value/l.qty)}</span>
     <small>${n(l.latency_ms)} ms · ${cash(l.fee)} fee</small></div>`).join('')}
   <div class="row rt-total"><strong>${n(plan.routed)} of ${n(qty)} shares</strong><strong>${cash(plan.net)}</strong></div>
   ${Object.keys(plan.skipped).length?`<small>${Object.entries(plan.skipped).map(([v,m])=>v+' · '+esc(m)).join(' &nbsp; ')}</small>`:''}`
 }
 function showPreview(){
  const el=$('rt-preview-body')
  el.innerHTML=preview?`${allocation(preview)}${!preview.accepted?notice(esc(preview.message)):''}
   ${preview.estimate?`<p>${n(preview.estimate.fill_pct,1)}% executable · ${preview.estimate.levels} levels ·
   ${preview.estimate.arrival_bp==null?'No midpoint cost':n(preview.estimate.arrival_bp,3)+' bp versus mid'} ·
   Model shift from rest ${preview.estimate.shift_paise} paise.</p>`:''}
   <p>Estimate includes venue fees. Submission checks the current books again.</p>`:
   '<p>Preview the allocation before sending a paper order. Each child respects the same price limit.</p>'
 }
 function report(){
  const list=frame.routes,p=list.find(r=>r.id===selected)||list[0]
  const pane=$('rt-report')
  if(!p){pane.innerHTML='<h2>Routing decisions</h2><p>No routed orders for this symbol yet. Choose a priority and preview an order.</p>';return}
  selected=p.id
  const pending=p.legs.some(l=>l.state==='UNCONFIRMED')
  const open=['OPEN','PARTIAL'].includes(p.status)
  const rows=p.legs.map(l=>[l.attempt,icon(l.venue),l.order_id?'#'+l.order_id:'—',l.qty,l.filled,
   price(l.filled?l.executed/l.filled:null),cash(l.venue_fee||0),l.latency_ms+' ms',esc(l.state),esc(l.reason||l.execution_id||'—')])
  const fees=p.legs.reduce((s,l)=>s+(l.venue_fee||0),0)
  const slippage=p.mid2&&p.filled?(p.side==='BUY'?1:-1)*10000*(2*p.value-p.mid2*p.filled)/(p.mid2*p.filled):null
  const opened=pane.querySelector('details')?.open
  const scroll=pane.querySelector('.scroll')?.scrollLeft
  pane.innerHTML=`<div class="row"><h2>Routing decisions</h2><div class="actions">
   <select aria-label="Route history" id="rt-history">${list.map(o=>ops.opt(o.id,'#'+o.id+' · '+o.side+' '+o.qty+' · '+o.policy,o.id===p.id)).join('')}</select>
   ${ops.badge(p.status,p.status==='FILLED'?'ok':'')}${open&&trade()?btn('cancel','Cancel remainder'):''}</div></div>
   <div class="rt-summary"><div><small>Filled</small><b>${n(p.filled)} / ${n(p.qty)}</b></div><div><small>Fill VWAP</small><b>${price(p.avg_price)}</b></div>
   <div><small>Venue fees*</small><b>${cash(fees)}</b></div><div><small>Slippage</small><b>${slippage==null?'—':n(slippage,3)+' bp'}</b></div></div>
   ${pending?notice('Acknowledgement pending. The worker checks committed prints before any reroute.'):''}
   ${p.reason?notice(esc(p.reason)):''}
   ${table(['Pass','Venue','Order','Sent','Filled','VWAP','Fee*','Delay','Status','Reference'],rows)}
   <details ${opened?'open':''}><summary>Why these venues? · ${p.decisions.length} routing ${p.decisions.length===1?'pass':'passes'}</summary>
   ${p.decisions.map((d,i)=>`<h3>${i?'Failover':'Initial allocation'} · ${time(d.at)} IST · ${esc(d.policy)}</h3>
    ${d.legs.map(l=>`<p>${icon(l.venue)} Quote #${l.seq} · ${l.levels.map(r=>n(r.qty)+' × '+cash(r.price)).join(', ')} · ${n(l.fee_ppm/100)} bp · ${l.fill_pct}% fill assumption</p>`).join('')}
    <p>${d.observations.map(v=>v.venue+' · '+esc(d.skipped[v.venue]||v.status)+' · '+n(v.age_ms)+' ms old').join(' &nbsp; ')}</p>`).join('')}
    <p>Lowest cost ranks prices after fees. Balanced adds a penalty for slower quotes and lower assumed fills. Fastest venue ranks delay first. The router skips stale or offline venues and prices outside your limit.</p></details>`
  if(scroll)pane.querySelector('.scroll').scrollLeft=scroll
 }
 function draw(next,force=false){
  if(!next||next.symbol!==symbol)return
  if(!force&&frame&&frame.session===next.session&&frame.sequence>=next.sequence)return
  const changed=force||!frame||next.revision!==frame.revision
  frame=next
  next.venues.forEach(venueCard)
  const {bids,asks}=next.book
  $('rt-spread').textContent=bids.length&&asks.length?'Spread '+cash(asks[0].price-bids[0].price):'No two-sided market'
  $('rt-depth').innerHTML=ladder(next.book)
  $('rt-budget').textContent=cash(next.available)+' free · '+next.shares+' available shares'
  $('rt-asof').textContent=time(next.at)+' IST'
  if(changed)report()
  enable()
 }
 function enable(){
  const locked=busy||!!uncertain||!connected
  const form=$('rt-form')
  form.querySelector('fieldset').disabled=locked||!live()
  for(const b of root().querySelectorAll('[data-mode],#rt-preview,[data-rt="cancel"],#rt-symbol'))b.disabled=locked||!live()
  const send=root().querySelector('[data-rt="send"]')
  if(send)send.disabled=locked||frame.halted||!preview?.accepted
  const retry=root().querySelector('[data-rt="retry"]')
  if(retry)retry.disabled=busy||!connected
  $('rt-connection').textContent=!live()?'OFFLINE SAMPLE':connected?'SIMULATED · STREAMING':'RECONNECTING'
 }
 function read(){
  const f=$('rt-form').elements
  return {symbol,side:f.side.value,qty:+f.qty.value,price:Math.round(+f.limit.value*100),policy:f.policy.value}
 }
 async function estimate(){
  if(!live()||busy||!connected)return
  const g=gen,id=++requestId
  const data=read()
  preview=null;enable()
  $('rt-preview-body').textContent='Checking limits and depth…'
  try{
   const p=await ops.request(api+'/preview',data,token)
   if(!valid(g)||id!==requestId)return
   preview=p;showPreview();enable()
  }catch(e){if(valid(g)&&id===requestId)$('rt-preview-body').textContent=e.message}
 }
 async function command(intent){
  if(busy||!connected||!live()||uncertain&&uncertain!==intent)return
  busy=true
  const g=gen
  uncertain=intent
  requestId++
  enable()
  $('rt-error').textContent=''
  try{
   const response=await fetch(intent.url,{method:'POST',cache:'no-store',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':token,'Idempotency-Key':intent.key},
    body:JSON.stringify(intent.body)})
   const out=await response.json()
   if(response.status<500)uncertain=null
   if(!valid(g))return
   if(!response.ok)throw Error(out.detail||'Paper command failed.')
   if(intent.url===api)selected=out.receipt.order_id
   preview=null;showPreview()
   if(out.frame)draw(out.frame)
   else{
    const latest=await ops.request(api+'?symbol='+encodeURIComponent(symbol))
    if(!valid(g))return
    draw(latest.frame)
   }
   report()
   $('rt-error').innerHTML=ops.badge(out.receipt.message+(out.replayed?' · already recorded':''),'ok')
  }catch(e){if(valid(g))error(e.message)}
  finally{
   busy=false
   if(valid(g)){frame.venues.forEach(venueCard);enable()}
  }
 }
 function error(message){
  $('rt-error').innerHTML=notice(esc(message))+(uncertain?
    'Confirmation missing. Retry the same instruction to check its receipt. '+btn('retry','Check receipt'):'')
 }
 function send(url,body){return command({url,body,key:crypto.randomUUID()})}
 function playback(r){
  const f=r.frames[0]
  $('rt-replay-controls').innerHTML=live()&&f?`<div class="actions">
   <button type="button" data-rt="at-${f.seq-1}" ${f.seq<=1?'disabled':''}>Previous</button>
   <input aria-label="Historical event" id="rt-event" type="range" min="1" max="${r.head}" value="${f.seq}">
   <button type="button" data-rt="at-${f.seq+1}" ${f.seq>=r.head?'disabled':''}>Next</button>
   ${btn('latest','Latest')}</div>`:''
  $('rt-playback').innerHTML=f?`<div class="row"><strong>Venue ${venue} · #${f.seq} / ${r.head}</strong>
    <small>${time(f.at)} IST · ${esc(f.kind)}${f.order_id?' · Order #'+f.order_id:''}</small></div>
   <div class="rt-tape"><div>${ladder(f)}</div>
   <div>${table(['Print','Shares','Price'],f.prints.map(t=>[t.order_id?'#'+t.order_id:'External',t.qty,cash(t.price)]),'No prints at this event.')}</div></div>`:
    '<p>No events recorded yet on this venue. Let the stream run for a moment and try again.</p>'
 }
 async function replay(at){
  const id=++playGen,g=gen
  const url=api+'/replay?symbol='+encodeURIComponent(symbol)+'&venue_id='+venue+(at?'&at='+at:'')
  try{
   const r=live()?await ops.request(url):{head:1,frames:[D.exchangeExample.routing.history[venue]]}
   if(valid(g)&&id===playGen)playback(r)
  }catch(e){if(valid(g)&&id===playGen)$('rt-playback').textContent=e.message}
 }
 async function verify(){
  const g=gen
  $('rt-proof').textContent='Replaying all three venues…'
  try{
   const data=await ops.request(api+'/verify?symbol='+encodeURIComponent(symbol))
   if(valid(g))$('rt-proof').innerHTML=ops.badge(data.ok?'Reconciled':'Review required',data.ok?'ok':'bad')+
     ` <small>Revision ${data.revision} · ${Object.entries(data.venues).map(([v,d])=>v+' · '+n(d.fills)+' fills / '+d.through+' events').join(' &nbsp; ')}</small>`
  }catch(e){if(valid(g))$('rt-proof').textContent=e.message}
 }
 function click(e){
  const b=e.target.closest('button')
  if(!b||b.disabled)return
  if(b.dataset.tab==='36')depthDesk.select(symbol)
  if(b.dataset.tab==='38')executionDesk.select(symbol)
  if(b.dataset.tab==='39')algorithmDesk.select(symbol)
  if(b.dataset.tab==='42')intelligenceDesk.select(symbol)
  const action=b.dataset.rt
  if(!action)return
  e.stopPropagation()
  if(action==='send'&&preview?.accepted)send(api,read())
  if(action==='retry'&&uncertain)command(uncertain)
  if(action==='cancel')send('/api/v1/paper/cancel',{order_id:selected})
  if(action==='verify')verify()
  if(action==='latest')replay()
  if(action.startsWith('at-'))replay(Number(action.slice(3)))
 }
 function change(e){
  const t=e.target
  if(t.id==='rt-symbol'){select(t.value);start()}
  if(t.id==='rt-history'){selected=Number(t.value);report()}
  if(t.id==='rt-replay-venue'){venue=t.value;replay()}
  if(t.id==='rt-event')replay(Number(t.value))
  if(t.dataset.mode)send(api+'/mode',{symbol,venue_id:t.dataset.mode,mode:t.value})
 }
 function mount(data){
  const nav=$('nav')
  if(nav.scrollHeight>nav.clientHeight)nav.scrollTop=nav.scrollHeight
  if(nav.scrollWidth>nav.clientWidth)nav.scrollLeft=nav.scrollWidth
  frame=data.frame
  symbol=frame.symbol
  token=data.csrf
  root().innerHTML=`<div class="row xr-top"><div class="actions">
    <select aria-label="Routing symbol" id="rt-symbol">${data.symbols.map(s=>ops.opt(s,s,s===symbol)).join('')}</select>
    <i id="rt-connection"></i><small id="rt-asof"></small></div>
    <div class="actions">${ops.nav(36,'Market depth')}${ops.nav(39,'Algo execution')}${ops.nav(38,'Execution quality')}${ops.nav(42,'Liquidity lab')}</div></div>
    <div class="rt-grid">${frame.venues.map(header).join('')}</div>
    <div class="rt-layout"><section><div class="row"><h2>Consolidated depth</h2><small id="rt-spread"></small></div>
    <div id="rt-depth"></div><small>Fictional venues · Open price levels only · Shares at each price</small></section>
    <section class="rt-ticket">${ticket()}<div role="status" id="rt-error"></div></section></div>
    <section id="rt-report"></section>
    <section><div class="row"><h2>Venue replay</h2><div class="actions">
    <select id="rt-replay-venue" aria-label="Replay venue">${opt({A:'Venue A',B:'Venue B',C:'Venue C'},venue)}</select>
    ${btn('latest','Load event')}${live()?btn('verify','Verify all venues'):''}</div></div>
    <div id="rt-proof" role="status"></div><div id="rt-replay-controls"></div>
    <div id="rt-playback"><p>Inspect an earlier book and its prints without placing an order.</p></div></section>
    <p>* Fill percentages are routing assumptions. Venue fees are estimates for comparison and are separate from the ledger and Trades &amp; charges. Schedules on the Algo execution tab keep using the original single book.</p>
    ${live()?'':ops.preview()}`
  draw(frame,true)
  preview=live()?null:data.preview
  showPreview()
  if(uncertain)error('A previous instruction needs confirmation.')
  if(!live())replay()
 }
 function connect(g){
  if(!valid(g))return
  const url=new URL(accessDesk.prefix+'/ws/v1/routing',location.href)
  url.protocol=location.protocol==='https:'?'wss:':'ws:'
  url.searchParams.set('symbol',symbol)
  const socket=ws=new WebSocket(url)
  const current=()=>valid(g)&&socket===ws
  function watchdog(){clearTimeout(timer);timer=setTimeout(()=>{if(current())socket.close()},8000)}
  watchdog()
  socket.onmessage=e=>{
   if(!current())return
   const next=JSON.parse(e.data)
   const first=!connected
   connected=true;watchdog();draw(next)
   if(first&&!uncertain&&$('rt-form').checkValidity())estimate()
  }
  socket.onclose=e=>{
   if(!current())return
   connected=false;clearTimeout(timer);enable()
   if(e.code===1008||e.code===1011){error('Stream unavailable. Check your session or verify the venue history.');return}
   timer=setTimeout(()=>connect(g),1600)
  }
 }
 async function start(){
  stop()
  const g=gen
  if(!live()&&!D.exchangeExample?.routing){root().innerHTML=ops.launch();return}
  root().innerHTML='<section>Opening simulated venues…</section>'
  root().onclick=click
  root().onchange=change
  root().onsubmit=e=>{e.preventDefault();estimate()}
  root().oninput=e=>{
   if(e.target.form?.id!=='rt-form')return
   if(e.target.name==='side')e.target.form.elements.limit.value=(Math.min(100000000,Math.max(1,frame.anchor+(e.target.value==='BUY'?50:-50)))/100).toFixed(2)
   requestId++;preview=null;showPreview();enable()
  }
  try{
   const data=live()?await ops.request(api+'?symbol='+encodeURIComponent(symbol)):D.exchangeExample.routing
   if(!valid(g))return
   mount(data)
   if(live())connect(g)
  }catch(e){
   if(valid(g))root().innerHTML=box('Smart routing unavailable',notice(esc(e.message))+ops.nav(41,'Retry'))
  }
 }
 return {view,start,stop,select}
})()
