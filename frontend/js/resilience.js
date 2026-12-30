'use strict'
// Faults execute in the CLI only. Uploaded reports stay in this view.
const resilienceDesk=(()=>{
 const {view,live,nav,badge,cash,save,request}=ops
 const path='/api/v1/ops/resilience'
 const labels={rollback:'Database interruption',duplicate:'Concurrent duplicate orders',stale:'Stale market data',
  mirror:'Redis mirror outage',lease:'Interrupted delivery',restore:'Verified restart',
  gap:'Missing trade after restore',tamper:'Ledger changed during review'}
 const phases={OPEN:'Processing open',HELD:'Recovery hold',BLOCKED:'Recovery blocked',REVIEW:'Review required'}
 const verbs={hold:'Place hold',check:'Compare records',resume:'Resume processing',return:'Return for review',isolate:'Startup hold'}
 const actions={hold:'Hold placed',check:'Records compared',resume:'Resume checked',return:'Returned for review',isolate:'Startup hold'}
 const fix=n=>Number.isFinite(n)&&n>=0
 function report(data){
  if(data?.format!=='edgedesk-resilience-1'||data.simulated!==true||!Array.isArray(data.results)||
     !Number.isFinite(Date.parse(data.finished))||data.results.length!==Object.keys(labels).length||
     !fix(data.seconds)||!(data.budget_seconds===null||fix(data.budget_seconds)&&data.budget_seconds>0))
   throw Error('Choose a complete Edge Desk resilience report.')
  const seen=new Set()
  let duration=0
  for(const r of data.results){
   if(!r||typeof r.id!=='string'||!Object.hasOwn(labels,r.id)||seen.has(r.id)||typeof r.ok!=='boolean'||
      !fix(r.seconds)||typeof r.detail!=='string'||r.detail.length>360)throw Error('Invalid or repeated scenario.')
   seen.add(r.id)
   duration+=r.seconds
  }
  const passed=data.results.every(r=>r.ok)&&(data.budget_seconds===null||data.seconds<=data.budget_seconds)
  if(Math.abs(duration-data.seconds)>.0002||data.passed!==passed)throw Error('The report totals or gate decision disagree.')
  return data
 }
 const stamp=value=>new Date(value).toLocaleString('en-GB',{dateStyle:'medium',timeStyle:'medium',timeZone:'Asia/Kolkata'})+' IST'
 const btn=(id,text,primary=false)=>`<button type="button" data-rs="${id}" class="${primary?'ops-primary':''}">${text}</button>`
 function example(matched){
  const checks=matched?{ok:true,expected:42,actual:42,missing:0,cash_delta_paise:0,settlement_gap:0,differences:[]}:
   {ok:false,expected:42,actual:41,missing:1,cash_delta_paise:152400,settlement_gap:0,differences:['decisions','positions','postings','cash']}
  const phase=matched?'REVIEW':'BLOCKED'
  return {phase,version:2,team:true,maker:'operator',captured:'2025-02-14T04:46:10Z',
   history:[{version:2,phase,action:'check',at:'2025-02-14T04:48:32Z',actor:'operator',checks,
     note:matched?'The restored book matches the retained receipt.':'A fill is absent from the recovered book.'},
    {version:1,phase:'HELD',action:'isolate',at:'2025-02-14T04:47:10Z',actor:'system',note:'Recovery startup requested',checks:{}}]}
 }
 function fixture(){
  const notes=['A retry committed once after a rollback.','Eight requests produced one order.',
   'An old quote could not fill an order.','Local updates continued when the mirror was unavailable.',
   'The reopened worker rejected an expired lease.','A second operator approved the verified copy.',
   'One missing trade kept processing paused.','Rechecking the ledger prevented an unsafe restart.']
  return report({format:'edgedesk-resilience-1',simulated:true,finished:'2025-02-14T04:50:00Z',budget_seconds:null,
   passed:true,seconds:5.56,results:Object.keys(labels).map((id,i)=>({id,detail:notes[i],ok:true,
    seconds:[.4,.62,.31,.01,.8,1.66,1.24,.52][i]}))})
 }
 function scorecard(telemetry,backup){
  const count=telemetry.window_requests,errors=telemetry.window_errors
  const rate=count?(count-errors)*100/count:null,age=backup?.verified?backup.age_seconds:null
  const tile=(name,val,foot,tone)=>`<div><small>${name}</small><strong class="${tone}">${val}</strong><small>${foot}</small></div>`
  const p=telemetry.p95_ms
  return `<div class="rs-scores">
   ${tile('Requests without 5xx',count?n(rate,3)+'%':'No traffic',n(count,0)+' responses · target 99.9%',rate!=null&&rate<99.9?'down':'')}
   ${tile('P95 latency',fix(p)?n(p,1)+' ms':'No samples','Target under 300 ms',p>=300?'down':'')}
   ${tile('Error budget used',count?n(errors/(count*.001)*100,1)+'%':'No traffic',n(errors,0)+(errors===1?' server error':' server errors'),errors>count*.001?'down':'')}
   ${tile('Last verified backup',fix(age)?n(age/60,1)+' min ago':'Unknown','Example freshness goal · 5 min',!fix(age)||age>300?'rs-amber':'')}
  </div>`
 }
 function controls(d,allowed,active){
  if(!active)return `<div class="rs-guide"><strong>${d.phase==='BLOCKED'?'Keep the book paused':'Ready for independent review'}</strong>
    <p>${d.phase==='BLOCKED'?'A later fill is missing. Compare the trade confirmations and restore a copy that includes it. Do not resend the order.':'A second operator can review the evidence. The server repeats the checks before restarting delivery.'}</p></div>
   <div class="rs-help">Explore either example. Live controls require Paper Desk.</div>
   <div class="rs-tools">${btn('gap','Missing fill',d.phase==='BLOCKED')}${btn('match','Matching book',d.phase==='REVIEW')}</div>`
  if(!allowed)return '<p>This session has read-only access.</p>'
  if(d.phase==='BLOCKED')return '<p>Inspect the missing interval and restore a more complete copy. The original receipt stays attached.</p>'
  if(d.phase==='REVIEW'&&d.team&&d.maker===d.viewer)return '<p>A different administrator or risk reviewer must check this recovery.</p>'
  const action=d.phase==='OPEN'?'hold':d.phase==='HELD'?'check':'resume'
  const needFile=d.phase==='OPEN'||!d.captured
  const hint=d.phase==='OPEN'?'Export a receipt while the book is healthy. Keep it apart from the database.':
   d.phase==='HELD'?'Use the latest trusted receipt saved before the incident. A mismatch keeps this copy blocked.':
   'The server will compare the book again before enabling orders, settlement and delivery.'
  return `<p>${hint}</p>
   ${d.phase==='OPEN'?btn('export','Save recovery receipt',true):''}
   <details class="rs-decision" ${d.phase!=='OPEN'?'open':''}><summary>${action==='hold'?'Place a recovery hold':'Record a decision'}</summary>
   <form id="rs-decision">
    ${needFile?'<label>Saved recovery receipt<input type="file" name="receipt" accept=".json,application/json" required></label>':''}
    <label>Reason<input type="text" name="note" required minlength="5" maxlength="200" placeholder="Explain the decision"></label>
    <label class="rs-consent"><input type="checkbox" required> ${action==='hold'?
     'I understand this stops orders, settlement and event delivery. A mismatch requires a new restore.':
     'I reviewed the evidence and authorize this decision.'}</label>
    <div class="rs-tools"><button type="submit" class="ops-primary" value="${action}">${verbs[action]}</button>
    ${d.phase==='REVIEW'?'<button type="submit" value="return">Return for review</button>':''}</div>
   </form></details>`
 }
 function evidence(d){
  const check=d.history.find(e=>e.checks?.differences)?.checks
  if(!check||d.phase==='OPEN'||d.phase==='HELD')return `<p>${d.captured?'Saved receipt · '+esc(stamp(d.captured)):
   'No receipt attached. Retain a separate copy before an incident.'}</p>`
  const pair=(k,v)=>`<div><small>${k}</small><b>${v}</b></div>`
  return `<div class="rs-compare">${pair('Receipt revision',n(check.expected,0))}${pair('Book revision',n(check.actual,0))}
   ${pair('Missing revisions',n(check.missing,0))}${pair('Cash difference',cash(check.cash_delta_paise))}</div>
   <p class="${check.ok?'up':'down'}">${check.ok?'Paper ledger, settlement and event records match.':
    'Review '+esc(check.differences.join(', '))+'.'}</p>`
 }
 function incident(d,allowed,active){
  const phase=d.phase,open=phase==='OPEN'
  const reasons={OPEN:'Financial processing is enabled.',HELD:'Writers and delivery are paused until the book is verified.',
   BLOCKED:'A discrepancy must be resolved before processing can resume.',REVIEW:d.team?'Waiting for independent approval.':'Confirm the reviewed evidence to resume.'}
  const index={OPEN:0,HELD:1,BLOCKED:2,REVIEW:3}[phase]
  const rail=['Open','Hold','Compare','Review'].map((s,i)=>`<li class="${i===index?'rs-here':i<index?'rs-done':''}"><i></i>${s}</li>`).join('')
  return `<section class="rs-state" data-phase="${phase}"><div class="row"><h2>Account recovery</h2>${badge(open?'Open':phase,open?'ok':phase==='BLOCKED'?'bad':'due')}</div>
   <ol class="rs-rail">${rail}</ol><h3>${phases[phase]}</h3><p>${reasons[phase]}</p>
   ${evidence(d)}${controls(d,allowed,active)}
   </section>`
 }
 function gate(data,preview){
  const passed=data?.results.filter(x=>x.ok).length
  const tag=!data?badge('Awaiting report'):data.passed?badge('Passed','ok'):badge('Failed','bad')
  const seconds=data?n(data.seconds,2)+' s':''
  return `<section class="rs-gate"><div class="row"><h2>Resilience tests</h2>${tag}</div>
   ${data?`<div class="rs-meter"><strong>${passed}<span> / 8</span></strong>
     <span>${preview?'Fictional results':'Imported report'} · ${seconds}</span></div>
     <div class="rs-bars" aria-hidden="true">${data.results.map(r=>`<i class="${r.ok?'':'rs-fail'}"></i>`).join('')}</div>
     <small>${esc(stamp(data.finished))}${data.budget_seconds===null?'':' · Time limit '+n(data.budget_seconds,2)+' s'}</small>
     ${data.budget_seconds!==null&&data.seconds>data.budget_seconds?'<p class="down">Time budget exceeded.</p>':''}
     <div class="rs-tests">${data.results.map(r=>`<details><summary><span class="${r.ok?'up':'down'}">${r.ok?'Pass':'Fail'}</span>
       <b>${labels[r.id]}</b><small>${n(r.seconds,2)} s</small></summary><p>${esc(r.detail)}</p></details>`).join('')}</div>`:
     '<p>Run the eight isolated scenarios, then open their JSON report here. No fault runs in this dashboard.</p>'}
   <details class="rs-how" ${data?'':'open'}><summary>Run tests locally</summary>
    <code>python -B -m edgedesk.diagnostics.resilience --output local/resilience.json</code>
    <p>Use a new filename for each run. Tests use temporary paper books.</p></details>
   <div class="rs-tools">${btn('import','Open test report')}<input id="rs-report" type="file" accept=".json,application/json" hidden></div>
   <small>Local evidence only. The GitHub release check also requires the offline and integration suites.</small></section>`
 }
 function timeline(d){
  return `<section><div class="row"><h2>Incident timeline</h2>${btn('download','Download incident')}</div>
   ${d.history.length?d.history.map(item=>`<div class="rs-log"><div><strong>${actions[item.action]}</strong>
     <small>${esc(item.actor)} · ${esc(stamp(item.at))}</small></div><span>${esc(item.note)}</span>
     ${badge(item.phase,item.phase==='BLOCKED'?'bad':'')}</div>`).join(''):'<p>No recovery decisions for this book.</p>'}
   <small>Last 30 decisions · newest first</small></section>`
 }
 async function readFile(file,limit){
  if(!file||file.size>limit)throw Error('Choose a smaller JSON file.')
  try{return JSON.parse(await file.text())}catch{throw Error('Cannot read this JSON file.')}
 }
 async function start(){
  const el=$('ops-45'),active=live(),allowed=active&&accessDesk.can('recover')
  el.classList.add('rs')
  let d,overview,loaded,preview=!active,busy=false
  const header=()=>`<div class="row ops-top"><div>${active?badge(overview.storage)+' '+badge(overview.source):badge('Fictional example','due')}
   <small> · Last ${overview.telemetry.window_seconds} s of HTTP traffic</small></div>
   <div class="rs-tools">${nav(27,'System health')}${nav(26,'Recovery centre')}${nav(46,'Deployments')}${active?btn('refresh','Refresh'):''}</div></div>`
  function draw(message=''){
   if(!el.isConnected)return
   el.innerHTML=`<div role="alert"></div>${header()}${message?`<p role="status">${esc(message)}</p>`:''}
    ${scorecard(overview.telemetry,overview.diagnostics?.backup)}
    <div class="rs-grid">${incident(d,allowed,active)}${gate(loaded,preview)}</div>${timeline(d)}`
  }
  async function load(){
   if(active){
    const [data,signals]=await Promise.all([request(path),request('/api/v1/ops/overview')])
    d=data;overview=signals
   }else{
    d=example(false);loaded=fixture()
    overview={telemetry:{window_requests:1250,window_errors:1,window_seconds:60,p95_ms:84},
     diagnostics:{backup:{verified:true,age_seconds:178}}}
   }
   draw()
  }
  async function safe(fn){
   if(busy)return
   busy=true;el.setAttribute('aria-busy','true')
   try{await fn()}catch(e){
    if(el.isConnected){
     const alert=el.querySelector('[role=alert]')
     if(alert){alert.textContent=e.message;alert.scrollIntoView({block:'nearest'})}
     else el.innerHTML='<section role="alert">'+esc(e.message)+' '+btn('refresh','Retry')+'</section>'
    }
   }finally{busy=false;el.removeAttribute('aria-busy')}
  }
  const download=(name,body)=>save(name+'.json',JSON.stringify(body,null,2),'application/json')
  el.addEventListener('click',e=>{
   const action=e.target.closest('[data-rs]')?.dataset.rs
   if(!action||busy)return
   if(action==='refresh')safe(load)
   if(action==='import')el.querySelector('#rs-report').click()
   if(action==='export'&&allowed)safe(async()=>download('recovery-receipt',await request(path+'/receipt')))
   if(action==='download')download('incident-'+d.version,{simulated:!active,phase:d.phase,version:d.version,history:d.history})
   if(!active&&['gap','match'].includes(action)){d=example(action==='match');draw()}
  })
  el.addEventListener('change',e=>{
   if(e.target.id!=='rs-report'||!e.target.files.length)return
   const file=e.target.files[0]
   e.target.value=''
   safe(async()=>{loaded=report(await readFile(file,65536));preview=false;draw('Local report loaded.')})
  })
  el.addEventListener('submit',e=>{
   e.preventDefault()
   if(!allowed||e.target.id!=='rs-decision'||!e.submitter)return
   const form=e.target,action=e.submitter.value
   safe(async()=>{
    const body={action,version:d.version,note:form.elements.note.value.trim()}
    if(form.elements.receipt)body.receipt=await readFile(form.elements.receipt.files[0],3072)
    d=await request(path+'/decision',body,d.csrf)
    draw(d.replayed?'Decision already recorded.':'Recovery decision recorded.')
   })
  })
  await safe(load)
 }
 return {view,start,report,fixture,gate}
})()
