'use strict'
// The report stays in this view. There is no load-generation endpoint.
const benchmarkDesk=(()=>{
 const labels={portfolio:'Portfolio',cases:'Surveillance',events:'Event log',overview:'System health',tick:'Quote write'}
 const queries={case_page:'Surveillance queue',recent_deliveries:'Recent deliveries'}
 const checks=['ledger','cash','surveillance','outbox','idempotency','writes']
 const number=v=>Number.isFinite(v)&&v>=0
 const count=v=>Number.isSafeInteger(v)&&v>=0
 const timings=v=>[v.p50_ms,v.p95_ms,v.p99_ms].every(number)&&v.p50_ms<=v.p95_ms&&v.p95_ms<=v.p99_ms
 const valid=v=>timings(v)&&count(v.requests)&&count(v.errors)&&v.requests>0&&v.errors<=v.requests&&
   number(v.sql_per_request)&&number(v.sql_ms_per_request)
 function parse(text){
  const d=JSON.parse(text)
  const ok=d?.schema==='edge-benchmark-1'&&d.transport==='ASGI'&&
   ['sqlite','postgresql'].includes(d.backend)&&['mixed','reads','writes'].includes(d.profile)&&
   typeof d.passed==='boolean'&&Number.isFinite(Date.parse(d.completed))&&count(d.warmup)&&
   Array.isArray(d.stages)&&d.stages.length>0&&d.stages.length<=6&&d.stages.every(s=>
    valid(s)&&count(s.clients)&&s.clients>0&&s.clients<=32&&number(s.rps)&&number(s.seconds)&&number(s.cpu_seconds)&&
    checks.every(k=>typeof s.checks[k]==='boolean')&&Array.isArray(s.failures)&&s.failures.every(x=>
      checks.concat(['p95','throughput','requests']).includes(x))&&
    Object.entries(s.routes).every(([k,v])=>Object.hasOwn(labels,k)&&valid(v))&&
    Object.values(s.routes).reduce((a,v)=>a+v.requests,0)===s.requests)&&
   count(d.database.rows)&&count(d.database.samples)&&Array.isArray(d.database.comparisons)&&
   d.database.comparisons.length===2&&d.database.comparisons.every(q=>
    q.matches===true&&count(q.returned)&&Object.hasOwn(queries,q.query)&&[q.before,q.after].every(m=>
     timings(m)&&Array.isArray(m.plan)&&m.plan.every(x=>typeof x==='string')))&&
   d.passed===d.stages.every(s=>!s.errors&&!s.failures.length&&checks.every(k=>s.checks[k]))
  if(!ok)throw Error('Invalid benchmark')
  return d
 }
 function plan(q){
  const before=q.before.p50_ms,after=q.after.p50_ms
  const change=before?Math.abs(100*(after-before)/before):null
  const delta=change===null?'':change<.05?'No change':n(change,1)+'% '+(after<before?'lower':'higher')
  return `<div class="bm-plan"><div class="row"><strong>${queries[q.query]}</strong><span class="${after<=before?'up':'down'}">${delta}</span></div>
   <div class="bm-times">${n(before,4)} <span>→</span> ${n(after,4)} ms</div>
   <small>Median · ${q.returned} identical rows in order</small>
   <details><summary>Compare query plans</summary>${[q.before,q.after].map((v,i)=>
     `<small>Migration ${i?'0020':'0019'}</small><pre>${esc(v.plan.join('\n'))}</pre>`).join('')}</details></div>`
 }
 function chart(stages,field,title,unit){
  const peak=Math.max(...stages.map(s=>s[field]),.0001)
  return `<div class="bm-chart"><h3>${title}</h3>${stages.map(s=>
   `<div class="bm-bar"><small>${s.clients} ${s.clients===1?'client':'clients'}</small>
    <div><i style="width:${s[field]/peak*100}%"></i></div><b>${n(s[field],2)} ${unit}</b></div>`).join('')}</div>`
 }
 function body(d,i){
  const s=d.stages[i],db=d.database,budgets=d.budgets||{}
  const goals=[number(budgets.min_rps)?'At least '+n(budgets.min_rps)+' req/s':'',
   number(budgets.max_p95_ms)?'P95 up to '+n(budgets.max_p95_ms)+' ms':''].filter(Boolean)
  return `<div class="row bm-caption"><strong>${d.backend==='sqlite'?'SQLite':'PostgreSQL'} · ${d.profile} · ASGI</strong>
   <small>${esc(new Date(d.completed).toLocaleString('en-IN'))} · ${s.requests} measured per stage · ${d.warmup} warm-up</small></div>
   ${goals.length?'<p>'+goals.join(' · ')+'</p>':''}
   <div class="bm-pair">${chart(d.stages,'rps','Throughput','req/s')}${chart(d.stages,'p95_ms','P95 latency','ms')}</div>
   <div class="row bm-stage"><div class="actions">${d.stages.map((v,j)=>
    `<button type="button" data-stage="${j}" aria-pressed="${i===j}" class="${i===j?'active':''}">${v.clients} ${v.clients===1?'client':'clients'}</button>`).join('')}</div>
   <span class="${s.failures.length?'down':'up'}">${s.failures.length?'Check '+esc(s.failures.join(', ')):'All six checks passed'}</span></div>
   <div class="bm-summary">${[['P50',n(s.p50_ms)+' ms'],['P95',n(s.p95_ms)+' ms'],['P99',n(s.p99_ms)+' ms'],['Errors',s.errors+' / '+s.requests]]
    .map(([label,value])=>`<div><small>${label}</small><b>${value}</b></div>`).join('')}</div>
   <div class="bm-routes">${table(['Route','Requests','Errors','P95 (ms)','P99 (ms)','SQL calls / req','SQL ms / req'],
    Object.entries(s.routes).sort((a,b)=>b[1].p95_ms-a[1].p95_ms).map(([k,v])=>
     [labels[k],v.requests,v.errors,n(v.p95_ms),n(v.p99_ms),n(v.sql_per_request),n(v.sql_ms_per_request)]))}</div>
   <small>${n(s.seconds)} s elapsed · ${n(s.cpu_seconds)} s process CPU · Closed loop, no network transit. Tail percentiles can be noisy with small samples.</small>
   <div class="row bm-caption"><strong>Database reads</strong><small>${n(db.rows,0)} rows per table · ${db.samples} runs per query</small></div>
   <div class="bm-pair">${db.comparisons.map(plan).join('')}</div>`
 }
 function create(){
  let report=null,index=0,error=false,ticket=0
  function render(){
   return `<section class="bm" id="bench-report"><div class="row"><h2>Load benchmarks</h2>
    ${report?ops.badge(report.passed?'Passed':'Review required',report.passed?'ok':'bad'):ops.badge('Local file')}</div>
    <div class="row bm-load"><label>${report?'Change report':'Open report'}<input type="file" accept=".json,application/json" id="bench-file"></label>
    ${report?'<button type="button" data-clear-report>Clear report</button>':'<small>Read locally in this browser · 256 KB maximum</small>'}</div>
    ${error?'<p role="alert" class="down">Choose a valid Edge Desk benchmark JSON file up to 256 KB.</p>':''}
    ${report?body(report,index):`<p>Compare concurrent paper requests and see how indexes affect query times. Run this command once in your project folder, then open the JSON report here.</p>
     <code>python -B -m edgedesk.diagnostics.benchmark --output local/benchmark.json</code>
     <small>For a quick preview, open examples/benchmark.example.json. This panel never starts a test or uploads your file.</small>`}</section>`
  }
  function attach(el){
   function update(){const root=el.querySelector('#bench-report');if(root)root.outerHTML=render()}
   el.addEventListener('change',async e=>{
    if(e.target.id!=='bench-file'||!e.target.files?.length)return
    const file=e.target.files[0],seq=++ticket
    try{
     if(file.size>262144)throw Error('Too large')
     const next=parse(await file.text())
     if(ticket!==seq)return
     report=next;error=false;index=0
    }catch{
     if(ticket!==seq)return
     report=null;error=true
    }
    update()
   })
   el.addEventListener('click',e=>{
    const b=e.target.closest('[data-stage],[data-clear-report]')
    if(!b||!report)return
    if(b.hasAttribute('data-clear-report')){ticket++;report=null;error=false}
    else index=Number(b.dataset.stage)
    update()
   })
  }
  return {render,attach}
 }
 return {create,parse,body}
})()
