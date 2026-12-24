'use strict'
const streamDesk = (() => {
 const panel = 'stream-desk'
 const state = {
  active:false, generation:0, socket:null, timer:0, retry:0, render:0,
  initial:null, upload:null, attempts:0, due:0,
  phase:'Connecting', last:0, data:null, events:[], history:new Map(),
  filter:'all', gaps:0, warning:'', cursor:0, tapeVersion:'', results:''
 }
 const ist = new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'})
 const time = value => Number.isFinite(Date.parse(value)) ? ist.format(new Date(value)) : '—'
 const price = p => Number.isSafeInteger(p)?(p<0?'−':'')+'₹'+(Math.abs(p)/100).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}):'—'
 const interval = ms => !Number.isFinite(ms)||ms<0?'—':ms<1000?n(ms,0)+' ms':ms<60000?n(ms/1000,1)+' s':ms<3600000?n(ms/60000,1)+' min':n(ms/3600000,1)+' h'
 const current = gen => state.active && gen===state.generation
 const inView = () => state.active && !!$(panel)
 const saved = () => !!window.SNAPSHOT
 const offline = () => !saved() && state.phase!=='Connected'
 const filterName = () => state.filter==='all'?'All events':state.filter==='account'?'Paper events':state.filter
 function status(){
  const d=state.data
  const phase = saved()?'Saved example':state.phase
  const badge = offline() || saved() ? 'sl-wait' : 'sl-on'
  const wait = state.due ? ' · retry in '+Math.max(1,Math.ceil((state.due-Date.now())/1000))+'s':''
  const feed = d?.feed_status || ({demo:'Simulated quotes',public:'Delayed public feed',monetry:'Monetry',kite:'Kite'}[d?.source]||'Waiting for the first event')
  const last = saved() ? 'Frozen at '+time(d?.at)+' IST' : state.last ? 'Last message '+interval(Math.max(0,Date.now()-state.last))+' ago' : state.phase==='Unavailable'?'Local stream service required':'Opening local stream'
  const stale = !saved() && offline() && d ? ' · Last known values only' : ''
  return `<div class="row"><div class="actions"><span class="sl-badge ${badge}" id="stream-status">${phase}</span>
   <span>${esc(feed)}</span><small>${last}${wait}${stale}</small></div><small>Sequence ${n(state.cursor)} · ${n(state.gaps)} gap${state.gaps===1?'':'s'}</small></div>`
 }
 function context(){
  const d=state.data
  if(state.phase==='Unavailable')return notice('The research-only server has no stream. Start <code>PaperDesk.cmd</code> and open <a href="http://127.0.0.1:8787/">the local dashboard</a>.')
  if(!d)return ''
  let message=d.source==='demo'?'Fictional prices update independently of your manual paper orders.':'Quotes are for monitoring only. Paper orders use the separate completed-bar feed.'
  if(saved())message='Fictional replay · WebSocket updates and statement comparison require the local Paper Desk service.'
  return `<p class="s">${message}</p>`+(state.warning?notice(esc(state.warning)):'')
 }
 function chart(points){
  if(points.length<2)return '<small class="sl-chart">Awaiting ticks</small>'
  const lo=Math.min(...points),hi=Math.max(...points)
  const x=i=>(3+94*i/(points.length-1)).toFixed(1)
  const y=p=>hi===lo?19:(34-30*(p-lo)/(hi-lo)).toFixed(1)
  const line=points.map((p,i)=>x(i)+','+y(p)).join(' ')
  const dir=points.at(-1)-points[0]
  const shade=dir===0?'muted':dir>0?'up':'down'
  return `<svg class="sl-chart ${shade}" viewBox="0 0 100 38" role="img" aria-label="${points.length} prices from ${price(points[0])} to ${price(points.at(-1))}">
   <polygon points="3,38 ${line} 97,38" fill="currentColor" opacity=".08"/>
   <polyline points="${line}" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" fill="none"/>
   <circle cx="97" cy="${y(points.at(-1))}" r="2.5" fill="currentColor"/></svg>`
 }
 function quoteBody(q){
  const points=state.history.get(q.symbol)||[]
  const delta=points.length>=2 && points.at(-1)===q.price ? q.price-points.at(-2) : null
  const move=delta===null?'—':`<span class="${delta===0?'muted':delta>0?'up':'down'}">${delta>0?'+':''}${price(delta)}</span>`
  const type=q.simulated?'Simulated':q.delayed?'Delayed':esc(q.feed||'Broker')
  const stale=q.stale||offline()?' · Stale':''
  return `<span class="row"><strong>${esc(q.symbol)}</strong><small class="${q.delayed||stale?'amber':''}">${type}${stale}</small></span>
   <span class="sl-price"><span><strong>${price(q.price)}</strong><small>Last move ${move}</small></span>${chart(points)}</span>
   <span class="row"><small>Qty ${n(q.volume)}</small><small>${time(q.at)} IST</small></span>`
 }
 function buttons(){
  const quotes=state.data?.quotes||[]
  return quotes.length?quotes.map(q=>`<button type="button" data-stream-symbol="${esc(q.symbol)}" aria-label="Filter events for ${esc(q.symbol)}" aria-pressed="${state.filter===q.symbol}">${quoteBody(q)}</button>`).join(''):'<div class="empty">Waiting for quotes. Check the feed connection and market hours.</div>'
 }
 function metrics(){
  const bus=state.data?.bus||{}
  const remote=bus.mode==='redis'
  const name=saved()?'Saved sample':remote?bus.connected?'Redis online':'Redis offline':'Local memory'
  const details=remote?[['Mirror queue',n(bus.queued)],['Mirrored / processed',n(bus.mirrored)+' / '+n(bus.processed)],['Mirror drops / errors',n(bus.dropped)+' / '+n(bus.errors)]]:[]
  const ticks=state.data?.quotes||[]
  const ages=ticks.map(q=>Date.parse(q.received)-Date.parse(q.at)).filter(ms=>ms>=0).sort((a,b)=>a-b)
  const median=ages.length?(ages[(ages.length-1)>>1]+ages[ages.length>>1])/2:null
  const fields=[['Event storage',name],['Buffer capacity',n(bus.capacity)],['Duplicates ignored',n(bus.duplicates)],...details,['Median quote lag',interval(median)]]
  if(state.data?.ignored)fields.push(['Source updates skipped',n(state.data.ignored)])
  const extra=remote&&!saved()&&(bus.last_error||!bus.connected)?notice(esc(bus.last_error||'Redis mirror unavailable. Monitoring continues in memory.')):''
  return fields.map(([label,value])=>`<div class="row sl-field"><small>${label}</small><span>${value}</span></div>`).join('')+extra+
    '<small class="sl-tip">Quote lag measures source time to local receipt across the latest quotes.</small>'
 }
 function audit(){
  const a=state.data?.reconciliation
  if(!a||typeof a.ok!=='boolean')return saved()?'<small>Account checks run in the local service. Open Paper desk for a fictional ledger.</small>':'<small>Waiting for account replay.</small>'
  const tally=`Revision ${n(a.revision)} · ${n(a.decisions)} decisions · ${n(a.postings)} postings`
  return `<div class="row"><strong class="${a.ok?'up':'down'}">${a.ok?'Matched':'Review needed'}</strong><small>${time(a.at)} IST</small></div>
   <p class="s">${tally}</p>${a.ok?'':notice((a.errors||[]).map(esc).join(' · ')||'Account replay failed.')}`
 }
 function tape(){
  const recent=state.events.filter(e=>state.filter==='all'||(state.filter==='account'?e.type==='account':e.symbol===state.filter)).slice(-40).reverse()
  const rows=recent.map(e=>{
   const account=e.type==='account'
   const value=account?`<span class="${e.accepted?'up':'amber'}">${e.accepted?'Accepted':'Declined'}</span>`:price(e.price)
   const label=account?'Paper · '+esc(e.action):esc(e.symbol)
   const detail=account?`#${n(e.revision)} · ${esc(e.message)}`:`${esc(e.feed)}${e.volume==null?'':' · '+n(e.volume)+' shares'}`
   return [n(e.seq),time(e.at),label,value,detail]
  })
  return table(['Seq','Time IST','Event','Value','Details'],rows,'No matching events in the current buffer.')
 }
 function comparison(){
  return `<section class="sl-compare"><div class="row"><h2>Compare a statement</h2><small>Read only · local service · CSV up to 16 KiB</small></div>
   <p>Include one cash row with total cash, including reservations. For each stock use total shares and total acquisition cost in rupees.</p>
   <form id="stream-form" class="actions">
    <label for="stream-csv">Statement CSV</label><input id="stream-csv" type="file" accept=".csv,text/csv" required>
    <button id="stream-check" type="submit">Compare with paper account</button>
   </form>
   <details><summary>View example format</summary><pre>symbol,qty,amount_inr
CASH,0,96800.00
INFY,2,3200.00</pre><small>Up to 100 data rows. Use plain amounts without currency symbols or grouping commas.</small></details>
   <div id="stream-result" role="status">${state.results}</div></section>`
 }
 function view(){
  if(saved()&&!state.data){
   if(!D.streamExample)return box('Stream preview','<p>Open PaperDesk.cmd for market monitoring and statement comparison.</p>')
   accept(D.streamExample)
  }
  return `<div id="${panel}">
   <div id="stream-header">${status()}</div>
   <div id="stream-context">${context()}</div>
   <div class="row sl-row"><h2>Quote monitor</h2><small>Select a stock to filter events · last 40 ticks per chart</small></div>
   <div id="stream-quotes">${buttons()}</div>
   <div class="cols"><section class="sl-events">
    <div class="row"><h2>Event tape</h2><div class="actions"><button type="button" data-stream-filter="all" aria-pressed="${state.filter==='all'}">All</button>
    <button type="button" data-stream-filter="account" aria-pressed="${state.filter==='account'}">Paper</button>
    <button id="stream-retry" type="button" data-stream-retry ${!offline()?'hidden':''}>Reconnect</button></div></div>
    <small id="stream-filter">${esc(filterName())} · latest 40</small>
    <div id="stream-tape">${tape()}</div></section>
    <div>${box('Event processing',`<div id="stream-bus">${metrics()}</div>`)}${box('Ledger replay',`<div id="stream-audit">${audit()}</div>`)}</div>
   </div>${saved()?'':comparison()}</div>`
 }
 function paint(){
  if(!inView())return
  $('stream-header').innerHTML=status()
  $('stream-context').innerHTML=context()
  $('stream-bus').innerHTML=metrics()
  $('stream-audit').innerHTML=audit()
  $('stream-retry').hidden=!offline()
  const form=$('stream-form')
  if(form)form.closest('section').hidden=state.phase==='Unavailable'
  const buttonsNow=$('stream-quotes').querySelectorAll('button')
  const quotes=state.data?.quotes||[]
  if(buttonsNow.length!==quotes.length || quotes.some((q,i)=>q.symbol!==buttonsNow[i].dataset.streamSymbol)){
   $('stream-quotes').innerHTML=buttons()
  }else{
   // Keep the same buttons focused while the WebSocket updates their contents.
   buttonsNow.forEach((button,i)=>{
    button.innerHTML=quoteBody(quotes[i])
    button.setAttribute('aria-pressed',String(state.filter===quotes[i].symbol))
   })
  }
  $(panel).querySelectorAll('[data-stream-filter]').forEach(button=>button.setAttribute('aria-pressed',String(button.dataset.streamFilter===state.filter)))
  const version=[state.data?.session,state.cursor,state.filter,state.gaps].join('|')
  if(version!==state.tapeVersion){
   const host=$('stream-tape')
   const last=host.querySelector('.scroll')
   const position=[last?.scrollLeft||0,last?.scrollTop||0]
   host.innerHTML=tape()
   const next=host.querySelector('.scroll')
   if(next){ next.scrollLeft=position[0]; next.scrollTop=position[1] }
   $('stream-filter').textContent=filterName()+' · latest 40'
   state.tapeVersion=version
  }
 }
 function schedule(){
  // Cap DOM work on fast feeds without dropping events from the local buffer.
  if(state.render)return
  state.render=setTimeout(()=>{state.render=0;paint()},250)
 }
 function accept(frame){
  if(!frame || !Array.isArray(frame.events) || !Array.isArray(frame.quotes) ||
      !Number.isSafeInteger(frame.cursor) || frame.cursor<0 || !frame.session)throw Error('Invalid stream frame.')
  const reset=state.data && (frame.session!==state.data.session||frame.cursor<state.cursor)
  // Opening the dashboard after a long-running worker is an initial snapshot.
  // Only flag lost events if this client had a prior cursor to resume.
  if(reset || (state.data && frame.gap)){
   state.gaps++
   state.events=[]
   state.history.clear()
   state.cursor=0
   state.warning=reset?'The stream restarted. Charts now use the new session.':'Earlier events expired from the buffer. Charts restart at the first available event.'
   if(reset){
    state.filter='all'
    state.results=''
    if($('stream-result'))$('stream-result').textContent=''
   }
  }
  for(const event of frame.events){
   if(!Number.isSafeInteger(event.seq)||event.seq<=state.cursor||event.seq>frame.cursor)continue
   state.cursor=event.seq
   state.events.push(event)
   if(event.type==='quote'&&Number.isSafeInteger(event.price)){
    const series=state.history.get(event.symbol)||[]
    series.push(event.price)
    if(series.length>40)series.shift()
    state.history.set(event.symbol,series)
   }
  }
  state.events=state.events.slice(-512)
  state.cursor=frame.cursor
  state.data=frame
  state.last=Date.now()
 }
 function disconnect(){
  clearTimeout(state.retry)
  state.retry=state.due=0
  state.initial?.abort()
  state.initial=null
  const ws=state.socket
  state.socket=null
  if(ws){
   ws.onclose=ws.onerror=ws.onmessage=null
   ws.close()
  }
 }
 function backoff(gen){
  if(!current(gen)||state.retry)return
  disconnect()
  const delay=Math.min(20000,1000*2**Math.min(5,state.attempts++))
  state.due=Date.now()+delay
  state.phase='Reconnecting'
  state.retry=setTimeout(()=>connect(gen),delay)
  paint()
 }
 async function connect(gen){
  if(!current(gen))return
  disconnect()
  state.phase=state.attempts?'Reconnecting':'Connecting'
  paint()
  try{
   if(!state.data){
    const initial=state.initial=new AbortController()
    const timeout=setTimeout(()=>initial.abort(),10000)
    try{
     const response=await fetch('/api/v1/stream',{cache:'no-store',signal:initial.signal})
     if(!current(gen))return
     if(response.status===404){
      state.phase='Unavailable'
      paint()
      return
     }
     if(!response.ok)throw Error()
     const frame=await response.json()
     if(!current(gen))return
     accept(frame)
     paint()
    }finally{clearTimeout(timeout)}
   }
   if(!current(gen))return
   const url=new URL(accessDesk.prefix+'/ws/v1/stream',window.location.href)
   url.protocol=location.protocol==='https:'?'wss:':'ws:'
   url.search=new URLSearchParams({cursor:state.cursor,session:state.data.session}).toString()
   const ws=state.socket=new WebSocket(url)
   state.started=Date.now()
   ws.onmessage=e=>{
    if(!current(gen)||ws!==state.socket)return
    try{
     accept(JSON.parse(e.data))
     state.phase='Connected'
     state.attempts=0
     schedule()
    }catch{backoff(gen)}
   }
   ws.onclose=ws.onerror=()=>backoff(gen)
  }catch{backoff(gen)}
 }
 function active(enabled){
  if(enabled===state.active)return
  state.active=enabled
  const gen=++state.generation
  clearInterval(state.timer)
  clearTimeout(state.render)
  state.render=0
  disconnect()
  state.upload?.abort()
  state.upload=null
  if(!enabled||saved())return
  state.attempts=0
  connect(gen)
  state.timer=setInterval(()=>{
   if(!current(gen))return
   if(state.socket && Date.now()-Math.max(state.last,state.started)>18000)backoff(gen)
   else if(inView())$('stream-header').innerHTML=status()
  },1000)
 }
 function comparisonResult(data){
  const rows=data.differences.map(row=>[esc(row.symbol),esc(row.reason),n(row.account_qty),n(row.statement_qty),n(row.delta_qty),price(row.account_paise),price(row.statement_paise),price(row.delta_paise)])
  const suffix=data.revision==null?'':` · revision ${n(data.revision)}`
  const title=data.ok?'Statement matched':rows.length===1?'1 discrepancy':n(rows.length)+' discrepancies'
  return `<p><strong class="${data.ok?'up':'down'}">${title}</strong> · ${n(data.checked)} checked${suffix}</p>`+
   (rows.length?'<small>Differences equal statement minus paper account.</small>'+table(['Stock','Reason','Paper qty','CSV qty','Δ qty','Paper amount','CSV amount','Δ amount'],rows):'')
 }
 async function compare(event){
  if(event.target.id!=='stream-form')return
  event.preventDefault()
  if(!inView()||saved()||state.upload)return
  const input=$('stream-csv')
  const file=input.files[0]
  if(!file)return
  const upload=state.upload=new AbortController()
  const timeout=setTimeout(()=>upload.abort(),15000)
  const gen=state.generation
  $('stream-check').disabled=input.disabled=true
  $('stream-result').textContent='Comparing locally…'
  let result
  try{
   if(file.size>16384)throw Error('Choose a CSV up to 16 KiB.')
   const csv_text=await file.text()
   const r=await fetch('/api/v1/paper',{cache:'no-store',signal:upload.signal})
   if(!r.ok)throw Error('Start the Paper Desk service to compare statements.')
   const account=await r.json()
   if(!account.csrf||account.mode!=='paper')throw Error('Paper account unavailable.')
   const response=await fetch('/api/v1/paper/statement',{method:'POST',signal:upload.signal,cache:'no-store',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':account.csrf},body:JSON.stringify({csv_text})})
   const data=await response.json()
   if(!response.ok)throw Error(typeof data?.detail==='string'?data.detail:'Check the CSV format and retry.')
   result=comparisonResult(data)
  }catch(error){
   result=notice(esc(error.name==='Error'?error.message:'Comparison unavailable. Check the local service.'))
  }finally{
   clearTimeout(timeout)
   if(current(gen)&&inView()){
    state.upload=null
    state.results=result
    $('stream-result').innerHTML=result
    $('stream-check').disabled=input.disabled=false
   }
  }
 }
 document.addEventListener('submit',compare)
 document.addEventListener('change',event=>{
  if(event.target.id==='stream-csv'){
   state.results=''
   $('stream-result').textContent=''
  }
 })
 document.addEventListener('click',event=>{
  const b=event.target.closest('#stream-desk button[type="button"]')
  if(!b||!inView())return
  event.stopPropagation()
  if(b.hasAttribute('data-stream-retry')){
   if(!saved()&&!state.upload){
    active(false)
    active(true)
   }
   return
  }
  const selected=b.dataset.streamSymbol||b.dataset.streamFilter
  if(!selected)return
  state.filter=state.filter===selected?'all':selected
  paint()
 },true)
 return {view,active}
})()
function streamView(){return streamDesk.view()}
function streamActive(enabled){streamDesk.active(enabled)}
