'use strict'
// The server supplies immutable projections. Playback never calls an order route.
const executionDesk=(()=>{
 const api='/api/v1/paper'
 const root=()=>$('ops-'+tab)
 const live=()=>ops.live()
 const symbols=items=>items.map(s=>ops.opt(s,s,s===symbol)).join('')
 const link=(t,text)=>ops.nav(t,text)
 const q=x=>Number.isFinite(x)?n(x):'—'
 const time=x=>x?esc(x.slice(11,19)):'—'
 const when=x=>x?esc(x.slice(0,19).replace('T',' '))+' IST':'—'
 const amount=(p,digits=3)=>Number.isFinite(p)?(p<0?'−':'')+'₹'+(Math.abs(p)/100).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:digits}):'—'
 const half=x=>Number.isFinite(x)?amount(x/2):'—'
 const bps=x=>Number.isFinite(x)?(x>0?'+':'')+n(x,3)+' bp':'—'
 const pctText=x=>Number.isFinite(x)?n(x)+'%':'—'
 const tone=v=>v>0?'down':v<0?'up':''
 const stat=(label,value,hint='')=>`<div><small>${label}</small><strong>${value}</strong><small>${hint}</small></div>`
 const row=(a,b)=>`<div class="row xr-line"><small>${a}</small><strong>${b}</strong></div>`
 const nav=(name,text,disabled=false)=>`<button type="button" data-xr="${name}" ${disabled?'disabled':''}>${text}</button>`
 let symbol='RELIANCE',side='',history,report,selected,frame,cache,token='',timer=null,gen=0,playing=false,delay=850
 function stop(){
  gen++
  pause()
 }
 function pause(){
  playing=false
  clearTimeout(timer)
  timer=null
  if($('xr-play'))$('xr-play').textContent='▶ Play'
 }
 function valid(g){return g===gen&&[37,38].includes(tab)&&root()?.isConnected}
 function view(){return `<div class="xr" id="ops-${tab}"><section role="status">Loading exchange data…</section></div>`}
 function top(data){
  return `<div class="row xr-top"><div class="actions">
    <select id="xr-symbol" aria-label="Exchange symbol" ${!live()?'disabled':''}>${symbols(data.symbols)}</select>
    ${tab===38&&live()?`<select id="xr-side" aria-label="Order side">${ops.opt('','Both sides',!side)}${ops.opt('BUY','Buys',side==='BUY')}${ops.opt('SELL','Sells',side==='SELL')}</select>`:''}
    <i>${live()?'SIMULATED':'OFFLINE SAMPLE'}</i></div>
    <div class="actions">${link(36,'Market depth')}${tab===37?link(38,'Execution quality'):link(37,'Exchange recovery')}${link(39,'Algo execution')}${link(41,'Smart routing')}
     ${live()?nav('reload','Refresh'):''}</div></div>
    <div id="xr-error" role="alert"></div>`
 }
 function start(){
  stop()
  cache=new Map()
  frame=null
  const g=gen
  root().onclick=clicked
  root().onchange=change
  root().oninput=e=>{if(e.target.id==='xr-range'){pause();$('xr-go').value=e.target.value}}
  load(g)
 }
 async function load(g){
  const replay=tab===37
  if(!live()&&!D.exchangeExample){root().innerHTML=ops.launch();return}
  try{
   const url=api+(replay?'/recovery':'/execution-quality')+'?symbol='+encodeURIComponent(symbol)+(!replay&&side?'&side='+side:'')
   const data=live()?await ops.request(url):D.exchangeExample[replay?'history':'quality']
   if(!valid(g))return
   symbol=data.symbol
   token=data.csrf||''
   if(replay){
    history=data
    for(const f of data.frames)cache.set(f.seq,f)
    root().innerHTML=top(data)+recovery(data)
    if(data.head)show(cache.get(data.head))
   }else{
    report=data
    selected=report.rows[0]?.id
    root().innerHTML=top(data)+quality(data)
    if(selected)detail()
   }
  }catch(e){
   if(valid(g))root().innerHTML=box('Exchange data unavailable',notice(esc(e.message))+ops.nav(tab,'Retry')+link(36,'Market depth'))
  }
 }
 function recovery(d){
  const h=d.head
  const last=d.startup
  const alerts=[...new Set([...(d.stats.warnings||[]),...(last?.warnings||[])])]
  const overview=`<div class="xr-stats">
    ${stat('Journal head',q(h),'Durable sequence')}
    ${stat('Snapshots',live()?q(d.snapshot_count):'—',live()?'First event + every '+d.interval:'Read-only playback')}
    ${stat('Last startup',last?.through?'#'+n(last.through):'—',last?.through?n(last.replayed)+' events replayed':'No history at startup')}
    ${stat('Restore time',last?.through?n(last.elapsed_ms,3)+' ms':'—',last?.events_per_second?q(last.events_per_second)+' events/s':'At startup')}
   </div>${alerts.map(w=>notice(esc(w))).join('')}`
  const tools=live()?`<section class="xr-check"><div class="row"><h2>Recovery checks</h2><div class="actions">
     ${nav('verify','Verify journal & ledger',!h)}${accessDesk.can('risk')?nav('drill','Run isolated crash drill'):''}</div></div>
    <div id="xr-result" role="status"><p>Verification replays this symbol from the beginning and checks its fills against the paper ledger.
    ${accessDesk.can('risk')?'The drill runs in a separate process using a temporary SQLite account.':''}</p></div></section>`:ops.preview()
  if(!h)return overview+box('No recorded events',`<p>Open Market depth for ${esc(symbol)}. The first simulated tick or paper order starts its history.</p>${link(36,'Open market depth →')}`)+tools
  return overview+`<section class="xr-controls">
   <div class="row"><div class="actions">
   ${nav('first','First')}\n<button type="button" id="xr-back" data-xr="back" aria-label="Previous event">◀</button>
   <button type="button" class="xr-accent" data-xr="play" id="xr-play">▶ Play</button>
   <button type="button" id="xr-next" data-xr="next" aria-label="Next event">▶</button>
   ${nav('last','Latest')}<select id="xr-speed" aria-label="Replay speed">${[1700,850,425,212].map((ms,i)=>ops.opt(ms,['0.5×','1×','2×','4×'][i],delay===ms)).join('')}</select></div>
   <div class="actions"><label>Event <input type="number" id="xr-go" min="1" max="${h}" step="1" value="${h}"></label>${nav('go','Go')}</div></div>
   <input id="xr-range" aria-label="Replay event" type="range" min="1" max="${h}" value="${h}">
   <div class="row"><small id="xr-position"></small><small id="xr-progress"></small></div></section>
   <div class="xr-layout"><section><div class="row"><h2>Historical order book</h2><span id="xr-kind"></span></div>
    <div id="xr-levels"></div><div id="xr-orders"></div></section>
    <section><div class="row"><h2>Event timeline</h2><small>IST</small></div><div id="xr-timeline"></div></section>
   </div>
   <div class="xr-layout"><section><div class="row"><h2>Trade tape</h2><small>At the selected event</small></div><div id="xr-prints"></div></section>
   <section><h2>Checkpoints</h2><div class="xr-snaps">${d.snapshots.map(s=>nav('at-'+s.seq,'#'+s.seq+' · '+time(s.at))).join('')||'<small>Offline example</small>'}</div>
    <p id="xr-source"></p><small>Replay is read-only. Refresh to include newer events.</small></section></div>`+tools
 }
 function show(f){
  if(!f||!$('xr-levels'))return
  frame=f
  $('xr-go').value=$('xr-range').value=f.seq
  $('xr-position').textContent='Event '+n(f.seq)+' of '+n(history.head)+' · '+time(f.at)+' IST'
  $('xr-progress').textContent='Paper revision '+f.revision+' · '+f.prints.length+' prints'
  $('xr-back').disabled=f.seq===1
  $('xr-next').disabled=f.seq===history.head
  $('xr-kind').innerHTML=ops.badge(f.kind+(f.order_id?' #'+f.order_id:''))
  const max=Math.max(1,...f.bids.concat(f.asks).map(r=>r.qty))
  const level=(r,bid)=>{
   if(!r)return '<span></span><span></span>'
   const size=`<span style="--width:${100*r.qty/max}%" class="xr-vol">${n(r.qty)}</span>`
   const price=`<b class="${bid?'up':'down'}">${r.own?'• ':''}${amount(r.price)}</b>`
   return bid?size+price:price+size
  }
  $('xr-levels').innerHTML=`<div class="xr-level"><small>Shares</small><small>Bid</small><small>Ask</small><small>Shares</small>
    ${Array.from({length:10},(_,i)=>level(f.bids[i],true)+level(f.asks[i],false)).join('')}</div>`
  $('xr-orders').innerHTML='<small>• Your resting orders · '+f.orders.length+'</small>'+f.orders.map(o=>row('#'+o.id+' '+o.side+' · priority '+o.priority,n(o.qty-o.filled)+' @ '+amount(o.price))).join('')
  const events=new Map(history.timeline.map(r=>[r.seq,r]))
  for(const [id,r] of cache)events.set(id,r)
  const list=[...events.values()].sort((a,b)=>Math.abs(f.seq-a.seq)-Math.abs(f.seq-b.seq)).slice(0,10).sort((a,b)=>b.seq-a.seq)
  $('xr-timeline').innerHTML=list.map(r=>`<button data-xr="at-${r.seq}" class="${r.seq===f.seq?'active':''}"><span>#${r.seq}</span><span>${esc(r.kind)}</span><small>${time(r.at)}</small></button>`).join('')
  $('xr-prints').innerHTML=table(['IST','Side','Price','Shares','Order'],f.tape.slice(0,6).map(t=>[time(t.at),t.side,amount(t.price),n(t.qty),t.order_id?'#'+t.order_id:'—']),'No trades at this point.')
  const s=history.stats
  $('xr-source').textContent=live()?'Last read used snapshot '+(s.checkpoint?'#'+s.checkpoint:'origin')+' and replayed '+s.replayed+' events in '+n(s.elapsed_ms,3)+' ms.':'This recording uses fictional trades.'
 }
 let seekVersion=0
 async function seek(at){
  const g=gen,version=++seekVersion
  if(!Number.isInteger(at)||at<1||at>history.head){$('xr-go').value=frame.seq;return}
  $('xr-error').textContent=''
  if(!cache.has(at)){
   try{
    const start=Math.max(1,at-4)
    const data=await ops.request(api+'/recovery?symbol='+encodeURIComponent(symbol)+'&at='+start+'&count='+Math.min(20,history.head-start+1))
    if(!valid(g)||version!==seekVersion)return
    history.stats=data.stats
    history.timeline=data.timeline
    cache=new Map(data.frames.map(f=>[f.seq,f]))
   }catch(e){
    if(valid(g)&&version===seekVersion){pause();$('xr-error').textContent=e.message}
    return
   }
  }
  show(cache.get(at))
 }
 async function play(){
  if(playing){pause();return}
  playing=true
  $('xr-play').textContent='Ⅱ Pause'
  const g=gen
  async function tick(){
   if(!valid(g)||!playing)return
   await seek(frame.seq===history.head?1:frame.seq+1)
   if(!valid(g)||!playing)return
   if(frame.seq===history.head)return pause()
   timer=setTimeout(tick,delay)
  }
  tick()
 }
 async function check(drill,b){
  const g=gen
  pause()
  b.disabled=true
  $('xr-result').textContent=drill?'Running the isolated SQLite crash drill…':'Replaying the journal and account…'
  try{
   const result=drill?await ops.request(api+'/recovery/drill',{},token):
    await ops.request(api+'/recovery/verify?symbol='+encodeURIComponent(symbol))
   if(!valid(g))return
   const title=drill?'Isolated crash drill':'Journal and ledger'
   const evidence=drill?`Lost acknowledgement · retry ${result.retry_recognized?'matched':'unrecognised'} · ${result.shares} shares in ${result.fills} fills · one debit of ${amount(result.debit)} · ${result.postings} ledger entries. No workspace changes.`:
    `${n(result.through)} events · ${n(result.fills)} exchange fills · ${n(result.postings)} paper ledger entries · ${n(result.elapsed_ms,3)} ms for replay. ${esc([...(result.errors||[]),...(result.warnings||[])].join(' '))}`
   $('xr-result').innerHTML=`<strong class="${result.ok?'up':'down'}">${title} · ${result.ok?'Passed':'Review needed'}</strong><p>${evidence}</p>`
  }catch(e){if(valid(g))$('xr-result').textContent=e.message}
  finally{b.disabled=false}
 }
 function quality(d){
  const s=d.summary
  const summary=`<div class="xr-stats">
    ${stat('Fill rate',pctText(s.fill_pct),q(s.filled)+' of '+q(s.requested)+' shares')}
    ${stat('Fill VWAP',amount(s.vwap,4),q(s.orders)+' accepted · '+q(d.rejected)+' rejected')}
    ${stat('Arrival slippage',bps(s.slippage_bps),q(s.covered)+' benchmarked tickets')}
    ${stat('Implementation shortfall',half(s.shortfall2),q(s.closed)+' eligible closed tickets')}
   </div>`
  if(!d.rows.length)return summary+box('No matching exchange orders',`<p>Choose a different symbol or side, or place an order in Market depth. Single-quote tickets are excluded.</p>${link(36,'Open market depth →')}`)
  const max=Math.max(1,...d.rows.map(o=>Math.abs(o.slippage_bps||0)))
  const tickets=d.rows.map(o=>{
   const v=o.slippage_bps
   return `<button data-xr="order-${o.id}" class="xr-ticket" aria-pressed="false">
    <span><strong>#${o.id} <span class="${o.side==='BUY'?'up':'down'}">${esc(o.side)}</span></strong>
    <small>${o.venue_id?'Venue '+esc(o.venue_id)+' · ':''}${o.parent_id?'Parent #'+o.parent_id+' · ':''}${esc(o.kind)} · ${esc(o.tif)} · ${time(o.at)}</small></span>
    <span>${q(o.filled)} / ${q(o.qty)}<small>${esc(o.status)}</small></span>
    <span class="xr-drift ${tone(v)}">${bps(v)}<span class="xr-axis"><span style="width:${50*Math.abs(v||0)/max}%;${v<0?'right':'left'}:50%"></span></span></span>
   </button>`
  }).join('')
  return summary+`<div class="xr-layout xr-quality"><section><div class="row"><h2>Exchange tickets</h2>${nav('export','Export CSV')}</div>
    <div class="xr-ticket xr-label"><small>Order · IST</small><small>Filled / total</small><small>Slippage</small></div>
    <div id="xr-tickets">${tickets}</div><p class="s">Positive costs are adverse. Negative costs indicate improvement against the arrival midpoint.</p></section>
    <section id="xr-detail"></section></div>
    <div class="xr-layout xr-quality"><section><div class="row"><h2>Cost breakdown</h2><small>Eligible closed tickets</small></div>
    ${row('Execution versus arrival',half(s.execution_cost2))}${row('Unfilled shares at cancellation',half(s.opportunity2))}
    ${row('Estimated charges',s.closed?amount(s.closed_fees):'—')}${row('Implementation shortfall',half(s.shortfall2))}
    <p>Charges use the current schedule (version ${d.settings_version}) across all daily paper fills. These analytics do not post fees.</p>
    ${link(33,'Trades & charges →')}</section>
    <section><h2>Side comparison</h2>${table(['Side','Shares','VWAP','Slippage'],Object.entries(d.by_side).map(([k,r])=>[k,n(r.filled),amount(r.vwap,4),bps(r.slippage_bps)]))}
    <p>Volume-weighted fill prices · All recorded tickets for this selection · Paper revision ${d.revision}</p></section></div>
    <details><summary>Benchmarks and coverage</summary><p>The decision benchmark is the midpoint of the external bid and ask at submission. No separate decision delay is assumed. Slippage uses filled shares and is weighted by arrival value. Effective spread is twice signed slippage.</p>
    <p>Shortfall adds estimated fees and the signed cost of cancelled shares at the paper mark. Replacements start new tickets and the original remainder incurs no missed-share cost. Open orders and missing references are excluded from shortfall. Waiting time uses recorded paper timestamps.</p></details>`
 }
 function detail(){
  const o=report.rows.find(r=>r.id===selected)
  if(!o)return
  for(const b of root().querySelectorAll('#xr-tickets button'))b.setAttribute('aria-pressed',String(b.dataset.xr==='order-'+selected))
  const mark=o.mid2?half(o.mid2):'No two-sided quote'
  const short=o.shortfall2==null?(['OPEN','PARTIAL'].includes(o.status)?'Open order':'Missing reference'):half(o.shortfall2)
  $('xr-detail').innerHTML=`<div class="row"><h2>Order #${o.id} · ${o.side}</h2>${ops.badge(o.status)}</div>
   <p>${when(o.at)} · ${esc(o.kind)} · ${esc(o.tif)}${o.replaces?' · replaces #'+o.replaces:''}</p>
   ${row('Arrival midpoint',mark)}${row('Fill VWAP',amount(o.vwap,4))}${row('Effective spread',bps(o.effective_spread_bps))}
   ${row('Time to first fill',o.first_ms==null?'—':q(o.first_ms)+' ms')}
   ${row('Estimated charges',amount(o.fees))}${row('Shortfall',short)}
   <h3>Execution legs</h3>${table(['Reference','Qty','Price','Fee'],o.fills.map(f=>[esc(f.id),q(f.qty),amount(f.price),amount(f.fee)]),'No fills recorded.')}
   <small>${o.replaced?'Replaced · remainder excluded from opportunity cost.':'Fill references match the settlement report.'}</small>`
 }
 function download(){
  const keys=['id','symbol','side','kind','tif','at','status','qty','filled','fill_pct','mid2','vwap','slippage_bps','effective_spread_bps','first_ms','fees','execution_cost2','opportunity2','shortfall2']
  const titles=['order_id','symbol','side','kind','tif','submitted_at','status','shares','filled','fill_pct','arrival_inr','vwap_inr','slippage_bps','effective_spread_bps','first_fill_ms','fees_inr','execution_inr','opportunity_inr','shortfall_inr']
  const lines=report.rows.map(o=>keys.map(k=>{
   const x=o[k]
   if(x==null)return ''
   if(k.endsWith('2'))return (x/200).toFixed(3)
   if(k==='vwap'||k==='fees')return (x/100).toFixed(5)
   return x
  }).join(','))
  ops.save('execution-'+symbol+'.csv',[titles.join(','),...lines].join('\r\n'),'text/csv')
 }
 function clicked(e){
  const b=e.target.closest('button')
  if(!b)return
  if(b.dataset.tab==='36')depthDesk.select(symbol)
  if(b.dataset.tab==='39')algorithmDesk.select(symbol)
  if(b.dataset.tab==='41')routingDesk.select(symbol)
  const key=b.dataset.xr
  if(!key||b.disabled)return
  e.stopPropagation()
  if(key==='reload')return start()
  if(key==='play')return play()
  if(key==='drill'||key==='verify')return check(key==='drill',b)
  if(key==='export')return download()
  if(key.startsWith('order-')){selected=Number(key.slice(6));detail();return}
  pause()
  if(key.startsWith('at-'))return seek(Number(key.slice(3)))
  seek(({first:1,back:frame.seq-1,next:frame.seq+1,last:history.head,go:Number($('xr-go').value)})[key])
 }
 function change(e){
  const t=e.target
  if(t.id==='xr-symbol'){symbol=t.value;start()}
  if(t.id==='xr-side'){side=t.value;start()}
  if(t.id==='xr-range'){pause();seek(Number(t.value))}
  if(t.id==='xr-speed')delay=Number(t.value)
 }
 return {start,stop,view,select:s=>{symbol=s;side=''}}
})()
