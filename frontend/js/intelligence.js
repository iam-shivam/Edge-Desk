'use strict'
// Both views share the paper session. Keep data and retry timers local to the active tab.
const intelligenceDesk=(()=>{
 const base='/api/v1/paper/',api=base+'liquidity',cases=base+'surveillance'
 const {input,nav,opt,badge,cash,request,live,save}=ops
 const scenarios={NORMAL:'Normal market',THIN:'Thin depth',WIDE:'Wide spreads',VOLATILE:'High volatility',CRASH:'Mid-run drop',OUTAGE:'Venue A offline'}
 const policies={LIQUIDITY:'Liquidity aware',COST:'Lowest cost',BALANCED:'Balanced',SPEED:'Fastest venue'}
 const labels={OPEN:'Open',REVIEW:'In review',ESCALATED:'Escalated',DISMISSED:'Dismissed',CLOSED:'Closed'}
 const choices=(map,v)=>Object.entries(map).map(([k,x])=>opt(k,x,k===v)).join('')
 const field=(label,name,map,v)=>`<label>${label}<select name="${name}">${choices(map,v)}</select></label>`
 const fmt=(x,suffix='',p=2)=>Number.isFinite(x)?n(x,p)+suffix:'—'
 const bp=x=>fmt(x,' bp',3)
 const when=t=>t?new Date(t).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'}):'—'
 const stats=rows=>`<div class="xr-stats">${rows.map(([label,value,help])=>`<div><small>${label}</small><strong>${value}</strong><small>${help}</small></div>`).join('')}</div>`
 const select=s=>{symbol=s}
 const root=()=>$('ops-'+tab),active=g=>g===gen&&[42,43].includes(tab)&&root()?.isConnected
 const view=()=>`<div id="ops-${tab}" class="xr rt intel" role="region">Opening paper data…</div>`
 let gen=0,symbol='RELIANCE',csrf,ws,timer,watch,historyGen=0,run,trace='TWAP',busy=false
 let filter='',offset=0,selected,inbox,scanGen=0,unsubscribe,fetching=false,rerun=false
 function stop(){
  unsubscribe?.();unsubscribe=null
  fetching=false;rerun=false
  gen++;historyGen++;scanGen++
  clearTimeout(timer);clearTimeout(watch);ws?.close();ws=null;busy=false;run=null;inbox=null
 }
 function error(message){$('iq-error').innerHTML=message?notice(esc(message)):''}
 function heat(frame){
  const m=frame.liquidity,eligible=frame.venues.filter(v=>v.eligible)
  $('iq-stats').innerHTML=stats([['Composite spread',bp(m.spread_bp),eligible.length+' of 3 venues eligible'],
   ['Bid depth',n(m.bid_qty),m.bid_near+' shares within 2 bp of mid'],
   ['Ask depth',n(m.ask_qty),m.ask_near+' shares within 2 bp of mid'],
   ['Imbalance',fmt(m.imbalance,'%'),m.imbalance==null?'No displayed depth':m.imbalance>0?'More shares bid':m.imbalance<0?'More shares offered':'Balanced depth']])
  const peak=Math.max(1,...eligible.flatMap(v=>[...v.bids,...v.asks].map(l=>l.qty)))
  const cells=(v,k)=>Array.from({length:6},(_,i)=>{
   const l=v.eligible&&v[k][k==='bids'?5-i:i]
   return l?`<span class="${k}" title="${esc(cash(l.price))} · ${l.qty} shares" style="--q:${Math.round(15+65*l.qty/peak)}%">${l.qty}</span>`:'<span>·</span>'
  }).join('')
  $('iq-map').innerHTML=`<div class="iq-heat"><small class="up">Bid size</small><small>Venue</small><small class="down">Ask size</small>
   ${frame.venues.map(v=>`<div class="iq-cells">${cells(v,'bids')}</div><b class="rt-${v.venue}">${v.venue}</b><div class="iq-cells">${cells(v,'asks')}</div>`).join('')}</div>`+
   table(['Venue','Status','Spread','Bid / ask','Depletion¹'],frame.venues.map(v=>[
    '<b class="rt-'+v.venue+'">'+v.venue+'</b>',esc(v.status),v.eligible?bp(v.liquidity.spread_bp):'—',
    v.eligible?v.liquidity.bid_qty+' / '+v.liquidity.ask_qty:'—',v.eligible?(v.impact.bids||0)+' / '+(v.impact.asks||0):'—']))
  $('iq-time').textContent=when(frame.at)+' IST'
 }
 function stream(g){
  const url=new URL(accessDesk.prefix+'/ws/v1/routing',location.href)
  url.protocol=location.protocol==='https:'?'wss:':'ws:'
  url.searchParams.set('symbol',symbol)
  const socket=ws=new WebSocket(url)
  const valid=()=>active(g)&&ws===socket
  function reset(){clearTimeout(watch);watch=setTimeout(()=>{if(valid())socket.close()},8500)}
  reset()
  socket.onmessage=e=>{
   if(!valid())return
   const f=JSON.parse(e.data)
   if(f.symbol!==symbol)return
   reset();heat(f)
   $('iq-feed').textContent='SIMULATED · STREAMING'
  }
  socket.onclose=e=>{
   if(!valid())return
   clearTimeout(watch)
   $('iq-feed').textContent='FROZEN · RECONNECTING'
   if([1008,1011].includes(e.code)){$('iq-feed').textContent='FROZEN · STREAM UNAVAILABLE';return}
   watch=setTimeout(()=>{if(valid())stream(g)},1800)
  }
 }
 function lab(data){
  const f=data.frame,c=D.exchangeExample?.intelligence?.lab.run.config
  symbol=f.symbol;csrf=data.csrf
  const can=live()&&accessDesk.can('settle')
  const cfg=live()?{}:c
  root().innerHTML=`<div class="row xr-top"><div class="actions">
   <select aria-label="Liquidity symbol" id="iq-symbol">${data.symbols.map(s=>opt(s,s,s===symbol)).join('')}</select>
   <i id="iq-feed">${live()?'CONNECTING':'OFFLINE SAMPLE'}</i><small id="iq-time"></small></div>
   <div class="actions">${nav(41,'Smart routing')}${accessDesk.can('monitor')?nav(43,'Trade surveillance'):''}</div></div>
   <div id="iq-error" role="alert"></div><div id="iq-stats"></div>
   <div class="iq-grid"><section><div class="row"><h2>Liquidity by venue</h2><small>Six levels per side</small></div>
   <div id="iq-map"></div>
   <p class="s">Best prices sit next to the venue letter. Darker cells show less depth. Hover for price.</p>
   <p class="s">¹ Bid and ask shares withheld at the last refresh. Paper fills consume depth and shift subsequent quotes. Pressure fades on each active tick.</p></section>
   <section class="rt-ticket"><div class="row"><h2>Impact experiment</h2>${badge('Paper only')}</div>
   <form id="iq-study"><fieldset ${can?'':'disabled'}>
    ${field('Market scenario','scenario',scenarios,cfg.scenario||'THIN')}
    ${field('Routing priority','policy',policies,'LIQUIDITY')}
    ${field('Side','side',{BUY:'Buy',SELL:'Sell'},'BUY')}
    ${input('Shares','qty',60,1,1000000)}
    ${input('Limit ₹','limit',(Math.min(f.anchor+80,100000000)/100).toFixed(2),.01,1000000,.01)}
    ${input('Intervals','slots',6,2,12)}
    ${input('POV share %','participation',20,1,100)}
    ${input('Pressure retained %','retention',65,0,95)}
    ${input('Paths','trials',cfg.trials||50,10,250)}${input('Seed','seed',42,0,2147483647)}
   </fieldset>${can?'<button class="xr-accent" type="submit">Compare schedules</button>':'<small>Read-only view</small>'}
   </form></section></div>
   <section><div class="row"><h2>Execution comparison</h2><div class="actions" id="iq-history"></div></div>
   <div id="iq-results" role="status">Checking saved experiments…</div></section>${ops.preview()}`
  heat(f)
  $('iq-study').onsubmit=submit
  $('iq-study').elements.side.onchange=e=>{
   $('iq-study').elements.limit.value=(Math.min(100000000,Math.max(1,f.anchor+(e.target.value==='BUY'?80:-80)))/100).toFixed(2)
  }
  $('iq-symbol').onchange=e=>{select(e.target.value);start()}
 }
 function traceView(){
  const row=run.result.results.find(r=>r.strategy===trace)
  const x=row.example
  $('iq-trace').innerHTML=`<div class="row"><h3>First path · ${n(x.filled)} filled · ${n(x.missed)} missed · ${cash(x.fees)} fees</h3>
   <select aria-label="Path schedule" id="iq-strategy">${run.result.results.map(r=>opt(r.strategy,r.strategy,r.strategy===trace)).join('')}</select></div>
   <div class="iq-plot">${x.trace.map(t=>`<div title="Interval ${t.slot} · ${t.filled} shares · shift ${t.shift} paise">
    <strong>${n(t.cumulative)}</strong><div><div style="height:${100*t.cumulative/run.config.qty}%"></div></div>
    <small>t${t.slot}</small><small>${t.shift>0?'+':''}${t.shift}p</small></div>`).join('')}</div>
   <small>Bars show cumulative fills. Signed paise below each interval show the model’s common price shift for the next tick.</small>`
  $('iq-strategy').onchange=e=>{trace=e.target.value;traceView()}
 }
 function exportRun(kind){
  if(kind==='json')return save('impact-'+run.id+'.json',JSON.stringify(run,null,2),'application/json')
  const keys=['strategy','fill_pct','no_fill','mean_bp','p50','p95','p99','fill_bp','impact_bp']
  const csv=[keys.join(','),...run.result.results.map(r=>keys.map(k=>r[k]??'').join(','))].join('\r\n')
  save('impact-'+run.id+'.csv',csv,'text/csv')
 }
 function results(data){
  run=data.run
  const body=$('iq-results')
  $('iq-history').innerHTML=run?`<select id="iq-saved" aria-label="Saved experiment">${data.items.map(i=>opt(i.id,
   when(i.at)+' · '+scenarios[i.config.scenario]+' · '+i.status,i.id===run.id)).join('')}</select>`:''
  if(!run){body.innerHTML='<p>Run a comparison to test five schedules against identical simulated price shocks. No orders will be placed.</p>';return}
  $('iq-saved').onchange=e=>history(e.target.value)
  if(run.status!=='done'){
   body.innerHTML=run.status==='failed'?notice('Experiment failed. Check the worker log and submit a new run.'):'<p>Worker · '+esc(run.status)+'…</p>'
   return
  }
  const c=run.config
  body.innerHTML=`<div class="row"><p><b>${esc(c.side)} ${n(c.qty)} ${esc(c.symbol)}</b> · ${cash(c.price)} limit · ${scenarios[c.scenario]} · ${policies[c.policy]}</p>
   <div class="actions"><button id="iq-csv">CSV</button><button id="iq-json">JSON</button></div></div>
   <small>${c.trials} paths · ${c.slots} intervals · ${c.participation}% participation · ${c.retention}% retained · Seed ${c.seed} · Snapshot ${when(run.source.at)} IST</small>
   ${table(['Schedule','Mean fill','Zero fills','Mean cost','P50','P95','P99','Paid¹','Impact²'],run.result.results.map(r=>[
    '<b>'+esc(r.strategy)+'</b>',fmt(r.fill_pct,'%'),r.no_fill,bp(r.mean_bp),bp(r.p50),bp(r.p95),bp(r.p99),bp(r.fill_bp),bp(r.impact_bp)]))}
   <p class="s">Cost includes venue fees and marks missed shares at the final unaffected reference. Positive values are adverse. ¹ Paid cost covers filled shares. ² Impact compares the same fills with a book free of this order’s earlier pressure. These are simulated estimates.</p>
   <div id="iq-trace"></div>`
  $('iq-json').onclick=()=>exportRun('json')
  $('iq-csv').onclick=()=>exportRun('csv')
  traceView()
 }
 async function history(id){
  clearTimeout(timer)
  const g=gen,h=++historyGen
  try{
   const data=live()?await request(api+'?symbol='+encodeURIComponent(symbol)+(id?'&run='+encodeURIComponent(id):'')):D.exchangeExample.intelligence.lab
   if(!active(g)||h!==historyGen)return
   results(data)
   if(data.items.some(r=>['queued','running'].includes(r.status)))timer=setTimeout(()=>history(run.id),1500)
  }catch(e){if(active(g)&&h===historyGen)error(e.message)}
 }
 async function submit(e){
  e.preventDefault()
  if(busy||!live())return
  const g=gen,f=e.target,body=Object.fromEntries(new FormData(f))
  for(const key of ['qty','slots','trials','seed','participation','retention'])body[key]=Number(body[key])
  body.price=Math.round(Number(body.limit)*100);delete body.limit
  busy=true;error('');f.querySelector('button').disabled=true
  try{
   const result=await request(api,{...body,symbol},csrf)
   if(active(g)){await history(result.id);if(active(g))$('iq-results').scrollIntoView({block:'nearest'})}
  }catch(e){if(active(g))error(e.message)}
  finally{if(active(g)){busy=false;f.querySelector('button').disabled=false}}
 }
 function surveillance(){
  root().innerHTML=`<div class="row xr-top"><div class="actions"><i>${live()?'PAPER ACCOUNT':'TRAINING EXAMPLE'}</i>
   <small id="iq-checkpoint"></small><small id="iq-live"></small></div><div class="actions">${nav(44,'Anomaly lab')}${nav(42,'Liquidity lab')}${nav(41,'Smart routing')}
   ${live()?'<button id="iq-refresh">Refresh</button>':''}</div></div>
   <div id="iq-error" role="alert"></div><div id="iq-stats"></div>
   <div class="iq-cases"><section><div class="row"><h2>Review queue</h2>
    <select aria-label="Case status" id="iq-filter">${choices({'':'All statuses',...labels},filter)}</select></div>
    <div id="iq-list"></div><div class="row" id="iq-pages"></div></section>
   <section id="iq-detail"></section></div>
   <section><h2>Detection rules</h2><p class="s">Scores set review priority. They are not fraud probabilities. Signals apply to this paper account and require human investigation.</p>
    <div id="iq-rules"></div></section>${ops.preview()}`
  $('iq-filter').onchange=e=>{filter=e.target.value;offset=0;selected=null;refresh()}
  if(live())$('iq-refresh').onclick=()=>refresh()
 }
 function detail(item){
  const pane=$('iq-detail')
  if(!item){
   pane.innerHTML='<h2>Evidence</h2><p>Choose a signal to inspect its source events. The worker checks new paper activity automatically.</p>'
   return
  }
  const a=item.evidence,steps=inbox.transitions[item.status]
  const controls=live()&&accessDesk.can('risk')&&steps.length
  pane.innerHTML=`<div class="row"><h2>${esc(a.label)}</h2>${badge(labels[item.status])}</div>
   <p>${esc(a.reason)}</p><small>${esc(item.symbol)} · ${esc(item.id)} · Policy v${a.policy||1} · ${when(item.at)} IST</small>
   ${a.explanation?anomalyDesk.explain(a.explanation):''}
   <div class="iq-facts">${Object.entries(a.facts).map(([k,v])=>`<span>${esc(k)} <b>${esc(v)}</b></span>`).join('')}</div>
   ${table(['Revision','Time IST','Order or fills','Side','Shares','Price','Cancelled'],a.events.map(r=>[
    '#'+r.revision,when(r.at),esc(r.fills?.join(', ')||(r.order_id?'#'+r.order_id:'—')),esc(r.side||'—'),n(r.qty),cash(r.price),
    r.cancel_revision?'#'+r.cancel_revision+' · '+fmt(r.seconds,'s',3):'—']))}
   <h3>Review history</h3>${item.history.length?item.history.map(h=>`<div class="line">
    <b>${esc(labels[h.status])}</b> · ${esc(h.actor)} <small>${when(h.at)} IST</small><p>${esc(h.note)}</p></div>`).join(''):'<small>Awaiting the first review.</small>'}
   ${controls?`<form id="iq-review"><label>Review note<textarea name="note" required minlength="5" maxlength="500" rows="3" placeholder="Record what you checked and why."></textarea></label>
    <div class="row"><select aria-label="Next status" name="status">${steps.map(s=>opt(s,labels[s],false)).join('')}</select>
    <button type="submit" class="xr-accent">Save review</button></div></form>`:''}
   <div class="actions iq-bottom"><button id="iq-evidence">Export evidence</button>
   ${nav(38,'Execution quality')}</div>`
  $('iq-evidence').onclick=()=>save('review-'+item.id+'.json',JSON.stringify(item,null,2),'application/json')
  if(controls)$('iq-review').onsubmit=e=>review(e,item)
 }
 function renderInbox(data){
  const count=s=>data.counts[s]||0
  $('iq-stats').innerHTML=stats([['Open',count('OPEN'),'Awaiting triage'],['In review',count('REVIEW'),'Investigation started'],
   ['Escalated',count('ESCALATED'),'Needs follow-up'],['Resolved',count('CLOSED')+count('DISMISSED'),count('DISMISSED')+' dismissed']])
  $('iq-rules').innerHTML=Object.values(data.rules).map(([score,title,reason])=>`<div class="line iq-rule">
   <b>${score} · ${esc(title)}</b><span class="s">${esc(reason)}</span></div>`).join('')
  const item=data.items.find(c=>c.id===selected)||data.items[0]
  selected=item?.id
  const total=filter?count(filter):Object.values(data.counts).reduce((x,y)=>x+y,0)
  $('iq-list').innerHTML=data.items.length?data.items.map(c=>`<button class="iq-case" aria-pressed="${selected===c.id}" data-case="${esc(c.id)}">
   <strong class="${c.score>=80?'down':'rt-warn'}">${c.score}</strong>
   <span><b>${esc(c.evidence.label)}</b><small>${esc(c.symbol)} · ${when(c.at)}</small></span>
   <small>${esc(labels[c.status])}</small></button>`).join(''):
   '<p class="s">'+(data.error||data.through!==data.revision?'Waiting for a verified scan.':'No signals match this view.')+'</p>'
  $('iq-pages').innerHTML=total>25?`<button data-page="-25" ${offset?'':'disabled'}>Previous</button>
    <small>${offset+1}–${offset+data.items.length} of ${total}</small>
    <button data-page="25" ${offset+25>=total?'disabled':''}>Next</button>`:''
  detail(item)
 }
 async function review(e,item){
  e.preventDefault()
  if(!live()||busy)return
  const g=gen,form=e.target
  const body={...Object.fromEntries(new FormData(form)),case_id:item.id,version:item.version}
  busy=true;error('');form.querySelector('button').disabled=true
  try{
   await request(cases+'/review',body,csrf)
   if(active(g)){selected=item.id;await refresh()}
  }catch(err){if(active(g))error(err.message)}
  finally{if(active(g)){busy=false;form.querySelector('button').disabled=false}}
 }
 async function refresh(poll=false){
  if(poll&&fetching){rerun=true;return}
  fetching=true
  clearTimeout(timer)
  const g=gen,q=++scanGen
  try{
   let data
   if(live())data=await request(cases+'?offset='+offset+(filter?'&status='+filter:''))
   else{
    const demo=D.exchangeExample.intelligence.inbox
    data={...demo,items:demo.items.filter(c=>!filter||c.status===filter)}
   }
   if(!active(g)||q!==scanGen)return
   const dirty=$('iq-review')?.elements.note.value||busy
   $('iq-checkpoint').textContent='Verified revision '+(data.through??'…')+' / '+data.revision+(poll&&dirty?' · Review in progress':'')
   if(data.error)error(data.error)
   if(poll&&(dirty||JSON.stringify(data)===JSON.stringify(inbox)))return
   if(!data.items.length&&offset){offset=Math.max(0,offset-25);return refresh()}
   inbox=data;csrf=data.csrf
   if(!data.error)error('')
   renderInbox(data)
  }catch(e){if(active(g)&&q===scanGen)error(e.message)}
  finally{
   if(active(g)&&q===scanGen){
    fetching=false
    if(live())timer=setTimeout(()=>refresh(true),rerun?100:4500)
    rerun=false
   }
  }
 }
 async function start(){
  stop()
  const g=gen
  if(!live()&&!D.exchangeExample?.intelligence){root().innerHTML=ops.launch();return}
  root().onclick=e=>{
   const b=e.target.closest('button')
   if(!b||b.disabled)return
   if(b.dataset.tab==='41')routingDesk.select(symbol)
   if(b.dataset.tab==='38')executionDesk.select(inbox?.items.find(i=>i.id===selected)?.symbol||symbol)
   if(b.dataset.case){selected=b.dataset.case;renderInbox(inbox)}
   if(b.dataset.page){offset+=Number(b.dataset.page);selected=null;refresh()}
  }
  try{
   if(tab===43){
    selected=null;filter='';offset=0;surveillance();await refresh()
    if(active(g)&&live())unsubscribe=anomalyDesk.listen(()=>refresh(true),'iq-live')
    return
   }
   const data=live()?await request(base+'routing?symbol='+encodeURIComponent(symbol)):D.exchangeExample.routing
   if(!active(g))return
   lab(data)
   if(live())stream(g)
   await history()
  }catch(e){if(active(g))root().innerHTML=box('Workspace unavailable',notice(esc(e.message))+nav(tab,'Retry'))}
 }
 return {view,select,start,stop}
})()
