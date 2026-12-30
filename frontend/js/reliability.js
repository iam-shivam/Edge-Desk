'use strict'
// The monitor reads operational metadata only. Replay targets the delivery index.
// No forms on these pages can submit a paper trade or a settlement instruction.
const reliabilityDesk=(()=>{
 const {live,view,cash,pnl,badge,nav,go,actions,request,opt,warn}=ops
 const api='/api/v1/ops'
 const names={25:'Event monitor',26:'Recovery centre',27:'System health'}
 const labels={delivered:'Delivered',processing:'Processing',pending:'Pending',retry:'Retry scheduled',dead:'Dead letter'}
 const colors={delivered:'ok',pending:'',processing:'',retry:'due',dead:'bad'}
 const canRecover=()=>live()&&accessDesk.can('recover')
 const metric=v=>Number.isFinite(v)?n(v):'—'
 const ms=v=>Number.isFinite(v)?n(v,v<10?2:1)+' ms':'—'
 const elapsed=t=>!Number.isFinite(t)?'—':t<60?n(t,1)+'s':t<3600?
  Math.floor(t/60)+'m '+Math.floor(t%60)+'s':Math.floor(t/3600)+'h '+Math.floor(t%3600/60)+'m'
 const button=(key,text,id='',cls='')=>`<button type="button" data-rel="${key}" data-id="${esc(id)}" class="${cls}">${text}</button>`
 const clock=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',
  hourCycle:'h23',hour:'2-digit',minute:'2-digit',second:'2-digit'})
 function stamp(value,short=false){
  if(value==null||value==='')return '—'
  const date=new Date(typeof value==='number'?value*1000:value)
  if(!Number.isFinite(date.valueOf()))return '—'
  const s=clock.format(date).replace(',','')
  return short?s.slice(-8):s
 }
 const section=(name,aside,html,cls='')=>`<section class="${cls}"><div class="row rl-title"><h2>${name}</h2>${aside}</div>${html}</section>`
 const line=(label,value)=>`<div><dt>${label}</dt><dd>${value}</dd></div>`
 const fact=(label,num,hint,color='')=>tile(label,`<span class="${color}">${num}</span>`,hint)
 const flag=e=>badge(labels[e.status]||e.status,colors[e.status]||'')
 const tone=(status)=>status>=500?'bad':status>=400?'due':'ok'
 const traceButton=(id,where='trace')=>id?button(where,esc(id.slice(0,10))+'…',id,'rl-code'):'—'
 const stat=(count,label)=>`<strong>${metric(count)}</strong> ${label}`
 let jump=null
 // All offline examples are fixed and fictional, including trace and event IDs.
 function example(){
  const epoch=Date.parse('2025-02-14T13:37:30+05:30')/1000
  const iso=s=>new Date(s*1000).toISOString()
  const hex=v=>String(v).repeat(8)
  const fixtures=[
   ['settlement.settle','pending','f417','maya',{cash_delta:-1520000,version:4}],
   ['approval.approved','processing','f417','maya',{proposal:7,operation:'settle'}],
   ['approval.proposed','delivered','a307','diya',{proposal:7,operation:'settle'}],
   ['paper.tick','retry','b502','diya',{revision:3,symbol:'INFY'}],
   ['paper.order','dead','e150','diya',{revision:2,symbol:'RELIANCE',accepted:true,cash_delta:-1520000}],
   ['paper.order','delivered','b005','diya',{revision:1,symbol:'INFY',accepted:false,cash_delta:0}],
   ['paper.genesis','delivered','abc0','system',{revision:0,cash_delta:10000000}]
  ]
  const events=fixtures.map(([kind,status,trace,actor,payload],i)=>{
   const created=epoch-[1,1,23,32,95,166,204][i],ref=fixtures.length-i
   const indexed=status==='delivered', attempts={pending:0,processing:1,retry:2,dead:3,delivered:1}[status]
   const history=i===5?[{at:created+16,actor:'maya',action:'replay',note:'Check the delivery projection.',attempt:1}]:[]
   return {event_id:hex('02b'+ref),sequence:ref,kind,ref:kind.split('.')[0]+'-'+ref,actor,
    trace_id:hex(trace),created,status,attempts,total_attempts:attempts+history.length,
    indexed,deliveries:Number(indexed)+history.length,duplicates:history.length,age:epoch-created,
    recoveries:0,payload:{book:kind.split('.')[0],...payload},actions:history,
    indexed_at:indexed?created+.1:null,delivered:indexed?created+.1+history.length*16:null,
    next_attempt:status==='retry'?epoch+12:null,lease_until:status==='processing'?epoch+28:null,
    last_error:['dead','retry'].includes(status)?'Delivery timeout':null}
  })
  const counts=Object.fromEntries(Object.keys(labels).map(s=>[s,events.filter(e=>e.status===s).length]))
  const outbox={total:events.length,counts,indexed:3,duplicates:1,cursor:7,oldest_age:95,delivery_p95_ms:100,
   cash:{paper:10000000,settlement:0},kinds:[...new Set(events.map(e=>e.kind))],
   worker:{enabled:true,alive:true,heartbeat:epoch-1,last_error:null}}
  const series=[8,11,7,10,9,12,4,8,13,18,14,6].map((requests,i)=>({
   at:iso(epoch-60+i*5),requests,errors:i===9?1:0,rejected:i===5?2:0}))
  const recent=events.slice(1,6).map((e,i)=>({trace_id:e.trace_id,at:iso(e.created),method:'POST',status:i===4?409:200,
   route:['/api/v1/approvals/{id}/approve','/api/v1/approvals','/api/v1/paper/tick','/api/v1/paper/order','/api/v1/paper/order'][i],
   latency_ms:[35.1,28,16,42.7,12][i]}))
  const routes=[['GET','/api/state',872,0,0,62,11,25,58],['GET','/api/v1/ops/overview',142,0,0,31,18,47,56],
   ['POST','/api/v1/paper/order',29,1,3,14,28,92,92],['GET','/api/v1/stream',180,0,0,12,10,19,21],
   ['POST','/api/v1/approvals',13,0,0,1,28,28,28]].map(([method,route,requests,errors,rejected,window_requests,p50_ms,p95_ms,p99_ms])=>
    ({method,route,requests,errors,rejected,window_requests,p50_ms,p95_ms,p99_ms,max_ms:p99_ms,sample_count:window_requests}))
  const telemetry={uptime_seconds:8580,requests:1236,errors:1,rejected:3,in_flight:2,peak_in_flight:8,
   statuses:{'2xx':1232,'4xx':3,'5xx':1},window_seconds:60,window_requests:120,window_errors:1,window_rejected:2,rps:2,error_pct:.83,p50_ms:14,
   p95_ms:47,p99_ms:89,max_ms:92,sample_count:120,series,recent,routes}
  return {events,source:'demo',storage:'SQLite',as_of:iso(epoch),outbox,telemetry,
   diagnostics:{tracing:{enabled:true,exported:1642,failed:0},
    backup:{verified:true,age_seconds:3300,timestamp:epoch-3300,bytes:1843200,verify_seconds:.57,files:1},
    surveillance:{ready:true,alive:true,error:false,backlog:0}},
   alerts:[{severity:'warning',message:'One event needs manual recovery.'}],
   workers:{risk:true,experiments:true,stream:true}}
 }
 function top(s){
  const d=s.data
  const info=live()?badge(d.source)+'<small>'+esc(d.storage)+' · '+stamp(d.as_of)+' IST</small>':badge('Fictional example','due')
  const links=Object.keys(names).filter(i=>+i!==s.page).map(i=>nav(i,names[i])).join('')+nav(45,'Reliability centre')
  const auto=live()&&s.page!==26?`<label class="rl-poll"><input type="checkbox" id="rel-auto" ${s.auto?'checked':''}> Every 10 seconds</label>`:''
  return `<div class="row ops-top">${actions(info)}${actions(links+auto+(live()?button('refresh','Refresh'):''))}</div>
   ${!live()?notice('Read-only fictional example. Start <code>PaperDesk.cmd</code> to inspect local events and services.') :''}`
 }
 function monitorSummary(s){
  const o=s.data.outbox,c=o.counts,open=c.pending+c.processing+c.retry
  const rail=Object.keys(labels).map(k=>c[k]?`<span class="rl-${k}" style="flex:${Number(c[k])}"></span>`:'').join('')
  const legend=Object.entries(labels).map(([k,label])=>button('status',
   `<span class="rl-key rl-${k}"></span>${label} <strong>${metric(c[k])}</strong>`,k,s.filters.status===k?'active':'')).join('')
  return tiles([fact('Committed events',metric(o.total),'Durable outbox'),
   fact('Indexed',metric(o.indexed),stat(o.duplicates,'duplicate deliveries'),'up'),
   fact('In queue',metric(open),stat(c.processing,'in progress')),
   fact('Dead letters',metric(c.dead),c.dead?'Review in Recovery centre':'No failed deliveries',c.dead?'down':'')])+
   `<section class="rl-volume"><div class="rl-rail" aria-hidden="true">${rail}</div>
    <div class="actions">${legend}</div></section>`
 }
 function filters(s){
  const f=s.filters
  const kinds=[...new Set([...s.data.outbox.kinds,...(f.kind?[f.kind]:[])])].sort()
  return `<form id="rel-filters">
   <label>Delivery state<select name="status">${opt('','All states',!f.status)+Object.entries(labels).map(([k,v])=>opt(k,v,k===f.status)).join('')}</select></label>
   <label>Event type<select name="kind">${opt('','All types',!f.kind)+kinds.map(k=>opt(k,k,k===f.kind)).join('')}</select></label>
   <label>Trace ID<input name="trace_id" placeholder="Exact trace ID" autocomplete="off" maxlength="64" value="${esc(f.trace_id)}"></label>
   ${actions('<button class="ops-primary" type="submit">Apply</button>'+button('reset','Clear'))}</form>`
 }
 function eventRows(s){
  const rows=s.list.items
  const menu=rows.map(e=>button('open',`<span><strong>#${esc(e.sequence)} · ${esc(e.kind)}</strong>${flag(e)}</span>
   <small>${stamp(e.created)} · ${esc(e.actor||'System')}</small>`,e.event_id,s.event?.event_id===e.event_id?'active':'')).join('')
  const pages=(s.pages.length?button('previous','← Newer'):'')+(s.list.has_more?button('next','Older →'):'')
  return section('Events',badge(rows.length+' shown'),
   `<div id="rel-events">${menu||'<p class="empty">No matching events. Change the filters or refresh the monitor.</p>'}</div>
    ${pages?actions(pages):''}`,'rl-index')
 }
 const recoveryAction=e=>e?.status==='dead'?'retry':e?.status==='delivered'?'replay':null
 function recoveryPanel(s,e){
  const action=recoveryAction(e)
  const history=(e.actions||[]).map(a=>`<li><div class="row"><strong>${esc(a.action)} · ${esc(a.actor||'Worker')}</strong>
   <small>${stamp(a.at)} IST</small></div><p>${esc(a.note)}</p></li>`).join('')
  let control=''
  if(s.page===25){
   control=button('recover','Recovery history →',e.event_id)
  }else if(!action)control='<p>Delivery is managed by the worker. Refresh to check progress.</p>'
  else if(canRecover()){
   const text=action==='retry'?'Retry delivery':'Replay delivery'
   control=`<form id="rel-action"><h3>${text}</h3>
    <p>${action==='retry'?'Queue this dead letter for another delivery attempt.':'Queue the same event again. The index checks its ID to prevent duplicate effects.'}
    This does not repeat the original financial operation.</p>
    <label>Reason<input name="note" required minlength="5" maxlength="200" placeholder="Describe the issue and why it is safe to proceed" autocomplete="off"></label>
    <button type="submit">Review ${action}</button>
    <div id="rel-confirm" role="status"></div></form>`
  }else control='<p>Read-only view. Recovery requires a personal Paper Desk or a team administrator or risk manager.</p>'
  return `<div class="rl-intervene">${control}</div>${history||s.page===26?
   `<h3>Recovery history</h3>${history?`<ol class="rl-history">${history}</ol>`:'<p>No manual actions for this event.</p>'}`:''}`
 }
 function detail(s){
  const e=s.event
  if(!e)return section('Event details','',`<p>Choose an event to inspect its delivery and audit information.</p>
   ${s.page===26&&s.filters.status!=='delivered'?button('status','Show delivered events','delivered'):''}`)
  const p=e.payload||{}
  const fields=[['Source book',p.book],['Operation',p.operation],['Symbol',p.symbol],['Order ID',p.order_id],
   ['Business time · IST',p.at?stamp(p.at):null],['Account revision',p.revision],
   ['Settlement version',p.version],['Approval request',p.proposal],['Business decision',typeof p.accepted==='boolean'?(p.accepted?'Accepted':'Declined'):null]]
  const audit=fields.filter(([,v])=>v!=null).map(([k,v])=>line(k,esc(v))).join('')+
   (Number.isFinite(p.cash_delta)?line('Cash change',pnl(p.cash_delta)):'')
  const times=[['Retry due',e.status==='retry'&&e.next_attempt],['Lease ends',e.status==='processing'&&e.lease_until],
    ['Indexed',e.indexed_at],['Acknowledged',e.delivered]]
   .filter(([,v])=>v).map(([k,v])=>line(k,stamp(v))).join('')
  return section('Event #'+esc(e.sequence),flag(e),
   `<div id="rel-detail"><strong>${esc(e.kind)}</strong> · ${esc(e.actor||'System')}
    <p>Queued ${stamp(e.created)} IST · Ref ${esc(e.ref)}</p>
    ${p.historical?badge('Imported history','due'):''}
    ${e.integrity===false?'<div class="ops-error">Event integrity check failed. Metadata hidden. Check a trusted backup before retrying.</div>':''}
    ${e.last_error?`<div class="ops-error">Last issue · ${esc(e.last_error)}</div>`:''}
    <dl class="rl-facts">${audit}${line('In delivery index',e.indexed?'Yes':'No')}
     ${line('Current attempts',metric(e.attempts))}
     ${line('Lifetime attempts',metric(e.total_attempts))}${line('Acknowledgements',metric(e.deliveries))}
     ${line('Duplicates blocked',metric(e.duplicates))}${line('Lease recoveries',metric(e.recoveries))}
     ${times}</dl>
    <div class="rl-ids"><small>Event ID</small><code>${esc(e.event_id)}</code>
     <small>Trace ID</small><code>${esc(e.trace_id)}</code></div>
    ${e.trace_id?actions(button('trace','Related events',e.trace_id)+button('inspect','HTTP trace',e.trace_id)):''}
    ${recoveryPanel(s,e)}</div>`,'rl-detail')
 }
 function eventView(s){
  const o=s.data.outbox
  const monitor=s.page===25?monitorSummary(s):
   `<section class="rl-recovery"><div>${badge(o.worker.alive?'Worker running':'Worker offline',o.worker.alive?'ok':'bad')}
   <h2>${metric(o.counts.dead)} dead letter${o.counts.dead===1?'':'s'} · ${metric(o.counts.retry)} scheduled for retry</h2>
   <p>Retry a failed delivery or replay a delivered event to check indexing. Paper orders and balances stay unchanged.</p></div>
   ${actions(button('status','Dead letters','dead',s.filters.status==='dead'?'active':'')+
    button('status','Delivered','delivered',s.filters.status==='delivered'?'active':''))}</section>`
  return monitor+filters(s)+`<div class="rl-grid">${eventRows(s)}${detail(s)}</div>
   <small>Times in IST · The delivery index totals changes recorded in events. It is separate from the current ledger.</small>
   <div class="actions rl-cash">Paper ${pnl(o.cash.paper)} · Settlement ${pnl(o.cash.settlement)} · Latest sequence ${metric(o.cursor)}</div>`
 }
 function traffic(t){
  const top=Math.max(...t.series.map(x=>x.requests),1)
  const bars=t.series.map(b=>{
   const info=stamp(b.at,true)+' · '+n(b.requests)+' requests · '+n(b.rejected)+' rejected · '+n(b.errors)+' errors'
   const bar=(c,k)=>c>0?`<span class="rl-${k}" style="height:${100*c/top}%"></span>`:''
   return `<div role="img" tabindex="0" aria-label="${info}" title="${info}">
    ${bar(b.requests-b.errors-b.rejected,'ok')}${bar(b.rejected,'retry')}${bar(b.errors,'dead')}</div>`
  }).join('')
  return section('Request volume',badge('5s buckets'),
   `<div class="rl-scale"><small>${metric(top)}</small><div class="rl-bars">${bars}</div><small>0</small></div>
    <div class="row rl-axis"><small>${stamp(t.series[0]?.at,true)} IST</small><small>Latest</small></div>
    ${actions(['ok','retry','dead'].map((k,i)=>`<small><span class="rl-key rl-${k}"></span>${['2xx / 3xx','4xx denied','5xx errors'][i]}</small>`).join(''))}`)
 }
 function latency(t){
  const times=[['P50',t.p50_ms],['P95',t.p95_ms],['P99',t.p99_ms],['Max',t.max_ms]]
  return section('Time to headers',badge(metric(t.sample_count)+' samples'),
   times.map(([k,v])=>`<div class="rl-meter">${k}<span><span style="width:${Math.max(0,Math.min(100,100*(v||0)/(t.max_ms||1)))}%"></span></span>
    <strong>${ms(v)}</strong></div>`).join('')+
   `<p><small>Nearest rank over up to 4,096 recent requests in the last ${metric(t.window_seconds)} seconds.</small></p>`)
 }
 function workers(d){
  const o=d.outbox,w=o.worker
  const items=[['Delivery worker',w.alive],['Risk reports',d.workers.risk],['Experiments',d.workers.experiments],['Stream',d.workers.stream]]
  return section('Workers and queues',badge('Heartbeat · '+stamp(w.heartbeat,true)),
   `<div class="rl-workers">${items.map(([label,ok])=>`<div><span>${label}</span>${badge(ok?'Running':'Stopped',ok?'ok':'bad')}</div>`).join('')}</div>
    ${w.last_error?`<p class="down">${esc(w.last_error)}</p>`:''}
    <dl class="rl-facts">${line('Waiting',metric(o.counts.pending))}${line('In progress',metric(o.counts.processing))}
     ${line('Automatic retries',metric(o.counts.retry))}${line('Dead letters',metric(o.counts.dead))}
     ${line('Oldest outstanding',elapsed(o.oldest_age))}${line('Delivery P95',ms(o.delivery_p95_ms))}</dl>`)
 }
 function alerts(d){
  const t=d.telemetry
  const entries=d.alerts.map(a=>`<div class="rl-alert">${badge(a.severity,a.severity==='critical'?'bad':'due')}<span>${esc(a.message)}</span></div>`).join('')
  return section('Alerts',badge(d.alerts.length?d.alerts.length+' active':'Clear',d.alerts.length?'due':'ok'),
   (entries||'<p>No active alerts reported at this refresh.</p>')+
   `<dl class="rl-facts">${line('API uptime',elapsed(t.uptime_seconds))}${line('Total requests',metric(t.requests))}
    ${line('4xx since startup',metric(t.rejected))}${line('5xx since startup',metric(t.errors))}</dl>
    ${live()&&accessDesk.can('monitor')?`<a href="${esc(accessDesk.prefix||'')}${api}/metrics" target="_blank" rel="noopener noreferrer">Prometheus metrics ↗</a>`:''}`)
 }
 function tracePanel(s){
  const hits=s.data.telemetry.recent.filter(x=>!s.trace||x.trace_id===s.trace)
  return section('Trace explorer',badge('Last 64 requests'),
   `<form id="rel-trace" class="actions"><label>Trace ID<input type="text" name="trace_id" autocomplete="off" maxlength="64"
    value="${esc(s.trace)}" placeholder="Exact trace ID"></label>
    <div class="actions"><button type="submit" class="ops-primary">Find trace</button>${button('reset','Clear')}</div></form>
    ${s.trace?`<div class="actions rl-trace-ref"><code>${esc(s.trace)}</code>${button('trace','Find durable events',s.trace)}</div>`:''}
    ${table(['Time · IST','HTTP route','Status','Latency','Trace ID','Events'],hits.map(x=>[stamp(x.at),
     esc(x.method)+' '+esc(x.route),badge(x.status,tone(x.status)),ms(x.latency_ms),
     traceButton(x.trace_id,'find'),button('trace','Related events',x.trace_id)]),
     'No matching request in the recent sample. Search for the trace in recorded events.')}
    <small>Route names hide identifiers. Only requests that produced durable events can have matching records.</small>`)
 }
 function diagnostics(d){
  if(!d.diagnostics)return ''
  const {tracing:t,backup:b,surveillance:m}=d.diagnostics
  const healthy=m.alive&&m.ready&&!m.error,old=b.verified&&b.age_seconds>86400
  return section('Monitoring and recovery',badge(live()?'Paper service':'Fictional example'),
   tiles([fact('OpenTelemetry',t.enabled?'Enabled':'Off',t.enabled?
    metric(t.exported)+' exported · '+metric(t.failed)+' failed':'Local request IDs only',t.failed?'down':''),
    fact('Surveillance',healthy?metric(m.backlog):m.error?'Error':m.alive?'Starting':'Stopped',
     healthy?'Revisions behind':'Check worker and checkpoint',healthy?'':'down'),
    fact('Backup age',b.verified?elapsed(b.age_seconds):'Unknown',b.verified?
     'Verified '+stamp(b.timestamp)+' IST':'No verified backup receipt',old?'down':''),
    fact('Restore check',b.verified?ms(b.verify_seconds*1000):'—',b.verified?
     metric(b.files)+(b.files===1?' file · ':' files · ')+n(b.bytes/1048576,2)+' MiB':'Use the local recovery tool')])+
   (d.diagnostics.recovery_phase&&d.diagnostics.recovery_phase!=='OPEN'?
    '<p class="down">Recovery hold active. Review the account in Reliability centre.</p>':'')+
   (old?'<p class="down">Last verified backup is over 24 hours old.</p>':'')+
   '<small>Prometheus reads <code>/api/v1/ops/metrics</code>. Age starts when the last verified backup began. Verify it again before restoring.</small>'+
   '<details class="rl-drill"><summary>Practice recovery</summary><p>Run in your project folder to restore a disposable paper account and measure the time to restart.</p>'+
   '<code>python -B -m edgedesk.operations.recovery drill</code><p>See docs/RECOVERY.md for saving your own book. Recovery commands run only from the terminal.</p></details>')
 }
 function health(s,benchmarks){
  const d=s.data,t=d.telemetry
  const summary=tiles([fact('Requests / sec',metric(t.rps),stat(t.window_requests,'recent requests')),
   fact('P95 latency',ms(t.p95_ms),'Last '+metric(t.window_seconds)+' seconds'),
   fact('Server errors',metric(t.error_pct)+'%',stat(t.window_errors,'5xx in window'),t.window_errors?'down':'up'),
   fact('In flight',metric(t.in_flight),'Peak '+metric(t.peak_in_flight))])
  const routes=[...t.routes].sort((a,b)=>(b.p95_ms||0)-(a.p95_ms||0))
  return summary+`<div class="rl-pair">${traffic(t)}${latency(t)}${workers(d)}${alerts(d)}</div>
   ${diagnostics(d)}${benchmarks.render()}<div id="rel-explorer">${tracePanel(s)}</div>`+
   section('Route performance',badge('By P95'),
    table(['Route','Requests','4xx','5xx','Recent','Samples','P50','P95','P99'],routes.map(r=>[
     esc(r.method)+' '+esc(r.route),metric(r.requests),metric(r.rejected),metric(r.errors),
     metric(r.window_requests),metric(r.sample_count),ms(r.p50_ms),ms(r.p95_ms),ms(r.p99_ms)]),
     'Route timings will appear after requests complete.')+
     '<small>Counts cover this process lifetime. Recent requests and latency samples cover the last minute, up to 256 timings per route.</small>')
 }
 function start(){
  const page=tab,el=$('ops-'+page),healthTab=page===27
  const landing=jump?.page===page?jump:null
  jump=null
  const blank=()=>({kind:'',status:'',trace_id:''})
  let s={page,auto:false,trace:landing?.trace||'',filters:{...blank(),
   status:page===26&&!landing?'dead':'',trace_id:landing?.trace||''},pages:[],id:landing?.id}
  let timer=null,pending=null,generation=0
  el.classList.add('rl')
  if(live()&&!accessDesk.can('monitor')){
   el.innerHTML=notice('This account cannot inspect operational records.')
   return
  }
  const benchmarks=healthTab?benchmarkDesk.create():null
  benchmarks?.attach(el)
  function draw(message=''){
   if(!el.isConnected)return
   pending=null
   el.innerHTML=`<div role="alert"></div>${top(s)}
    ${message?`<div class="ops-success" role="status">${esc(message)}</div>`:''}
    ${healthTab?health(s,benchmarks):eventView(s)}`
  }
  function browsing(){
   return document.hidden||el.contains(document.activeElement)&&document.activeElement.id!=='rel-auto'
  }
  function schedule(){
   clearTimeout(timer)
   if(!s.auto||!el.isConnected||page===26||!live())return
   timer=setTimeout(()=>{
    if(!el.isConnected)return
    if(browsing()||el.hasAttribute('aria-busy'))schedule()
    else load({},true)
   },10000)
  }
  async function listing(next){
   if(!live()){
    const items=next.data.events.filter(e=>Object.entries(next.filters).every(([k,v])=>!v||e[k]===v))
    return {items,has_more:false}
   }
   const params=new URLSearchParams({limit:'50'})
   const before=next.pages.at(-1)
   if(before)params.set('before',before)
   for(const [k,v] of Object.entries(next.filters))if(v)params.set(k,v)
   return request(api+'/events?'+params)
  }
  async function load(changes={},background=false){
   const ticket=++generation,next={...s,...changes}
   clearTimeout(timer)
   if(!background)el.setAttribute('aria-busy','true')
   try{
    next.data=live()?await request(api+'/overview'):example()
    if(!healthTab){
     next.list=await listing(next)
    // A deep link can come from an older page or an event without an HTTP
    // trace. Never substitute another event in the recovery form.
    const row=next.id?next.list.items.find(x=>x.event_id===next.id):next.list.items[0]
    next.id=next.id||row?.event_id
    next.event=next.id&&live()?await request(api+'/events/'+encodeURIComponent(next.id)):row
    }
    if(!el.isConnected||ticket!==generation||background&&browsing())return
    next.auto=s.auto
    if(background)next.trace=s.trace
    const offset=background&&page===25?$('rel-events')?.scrollTop:0
    s=next
    draw()
    if(offset&&$('rel-events'))$('rel-events').scrollTop=offset
    if(landing&&healthTab&&s.trace&&!background)$('rel-explorer').scrollIntoView({block:'start'})
   }catch(e){
    if(ticket===generation)warn(el,e)
   }finally{
    if(ticket===generation){
     el.removeAttribute('aria-busy')
     schedule()
    }
   }
  }
  function clearReview(){
   pending=null
   el.querySelector('#rel-confirm')?.replaceChildren()
  }
  function review(form){
   const what=recoveryAction(s.event)
   if(!what||!canRecover()||page!==26)return
   const note=form.elements.note.value.trim()
   if(note.length<5||note.length>200){
    form.elements.note.setCustomValidity('Use 5 to 200 characters.')
    form.elements.note.reportValidity()
    return
   }
   pending={what,note,id:s.event.event_id}
   const panel=$('rel-confirm')
   panel.innerHTML=`<div class="ops-review"><strong>${what==='retry'?'Retry':'Replay'} event #${esc(s.event.sequence)}?</strong>
    <p>${esc(s.event.kind)} · ${esc(note)}</p><p>Confirm to queue the event and record your reason.</p>
    ${actions(button('confirm','Confirm '+what,'','ops-primary')+button('dismiss','Cancel'))}</div>`
   panel.scrollIntoView({block:'nearest'})
  }
  async function confirm(){
   if(!pending||page!==26||!canRecover()||pending.id!==s.event?.event_id||
    pending.what!==recoveryAction(s.event)||el.dataset.mutating)return
   const {id,what,note}=pending
   clearReview()
   el.dataset.mutating='1'
   try{
    const item=await request(api+'/events/'+encodeURIComponent(id)+'/'+what,{note},s.data.csrf)
    if(!el.isConnected)return
    // Keep the receipt visible even when its new status no longer matches
    // the old list filter. Queue counts remain timestamped until refresh.
    s.event=item
    s.list.items=s.list.items.filter(x=>x.event_id!==id||!s.filters.status||s.filters.status===item.status)
     .map(x=>x.event_id===id?item:x)
    draw((item.replayed?'Already recorded':'Delivery queued')+' · Event #'+item.sequence+'. Refresh to see current queue counts.')
    el.scrollIntoView({block:'start'})
   }catch(e){warn(el,e)}
   finally{delete el.dataset.mutating}
  }
  function focusTrace(id){
   s.trace=id
   el.querySelector('[role=alert]')?.replaceChildren()
   $('rel-explorer').innerHTML=tracePanel(s)
   $('rel-explorer').scrollIntoView({block:'start'})
  }
  const filter=filters=>load({filters,pages:[],id:null})
  el.addEventListener('input',e=>{
   if(e.target.name==='note'){e.target.setCustomValidity('');clearReview()}
  })
  el.addEventListener('change',e=>{
   if(e.target.id==='rel-auto'){s.auto=e.target.checked;schedule()}
  })
  el.addEventListener('submit',e=>{
   e.preventDefault()
   if(el.dataset.mutating||el.hasAttribute('aria-busy'))return
   const f=e.target
   if(f.id==='rel-action')return review(f)
   if(!['rel-trace','rel-filters'].includes(f.id))return
   const params=Object.fromEntries(new FormData(f))
   params.trace_id=params.trace_id.trim().toLowerCase()
   if(params.trace_id&&!/^[a-f0-9]{32}$/.test(params.trace_id)){
    warn(el,Error('Use the full 32-character hexadecimal trace ID.'))
    return
   }
   if(f.id==='rel-trace')return focusTrace(params.trace_id)
   filter(params)
  })
  el.addEventListener('click',async e=>{
   const b=e.target.closest('[data-rel]')
   if(!b)return
   e.stopPropagation()
   if(el.dataset.mutating||el.hasAttribute('aria-busy'))return
   const {rel:key,id}=b.dataset
   if(key==='confirm')return confirm()
   clearReview()
   if(key==='refresh')return load()
   if(key==='reset')return healthTab?focusTrace(''):filter(blank())
   if(key==='status')return filter({...blank(),status:id})
   if(key==='find')return focusTrace(id)
   if(key==='trace'||key==='inspect'||key==='recover'){
    if(key==='trace'&&page===25)return filter({...blank(),trace_id:id})
    const target={trace:25,inspect:27,recover:26}[key]
    jump={page:target,trace:key==='recover'?s.event?.trace_id:id,id:key==='recover'?id:null}
    return go(target)
   }
   if(key==='previous')return load({id:null,pages:s.pages.slice(0,-1)})
   if(key==='next')return load({id:null,pages:[...s.pages,s.list.next_before||s.list.items.at(-1)?.sequence]})
   if(key==='open'){
    const row=s.list.items.find(x=>x.event_id===id)
    if(!row)return
    el.setAttribute('aria-busy','true')
    try{
     const item=live()?await request(api+'/events/'+encodeURIComponent(id)):row
     if(!el.isConnected)return
     s.event=item;s.id=id
     const offset=$('rel-events').scrollTop
     draw()
     $('rel-events').scrollTop=offset
     if(matchMedia('(max-width: 860px)').matches)$('rel-detail')?.scrollIntoView({block:'start'})
    }catch(err){warn(el,err)}
    finally{el.removeAttribute('aria-busy')}
   }
  })
  load()
 }
 return {view,start}
})()
