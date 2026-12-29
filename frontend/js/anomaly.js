'use strict'
// The socket sends invalidations only. Account-scoped HTTP supplies the evidence.
const anomalyDesk=(()=>{
 const {live,nav,opt,request,input,badge}=ops,api='/api/v1/paper/surveillance/'
 const root=()=>$('ops-44')
 let gen=0,unsubscribe,poll,loading=false,again=false,data,selected,pending=false,dirty=false,mounted=false
 const valid=g=>gen===g&&tab===44&&root()?.isConnected
 const view=()=>'<div id="ops-44" class="xr intel an">Loading anomaly monitor…</div>'
 const metric=(x,unit='',places=1)=>Number.isFinite(x)?n(x,places)+unit:'—'
 const stamp=t=>new Date(t).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour12:false})
 const explain=rows=>`<h3>Why this score?</h3>
  <div class="an-explain">${table(['Feature','Observed','Training median','Score change¹'],rows.map(r=>[
    esc(r.name),r.name==='Size multiple'&&r.observed===0?'&lt;0.001':n(r.observed,3),n(r.typical,3),`<b class="${r.delta>0?'rt-warn':''}">${r.delta>0?'+':''}${n(r.delta)}</b>`]))}</div>
  <small>¹ Observed score minus the score after replacing one feature with its training median. Positive values increased isolation. Changes need not add up.</small>`
 function listen(onChange,indicator){
  let ended=false,socket,retry,timeout
  const status=s=>{if(!ended&&$(indicator))$(indicator).textContent=s}
  function open(){
   if(ended)return
   const u=new URL(accessDesk.prefix+'/ws/v1/surveillance',location.href)
   u.protocol=u.protocol==='https:'?'wss:':'ws:'
   const ws=socket=new WebSocket(u)
   const arm=()=>{clearTimeout(timeout);timeout=setTimeout(()=>ws.close(),11500)}
   arm()
   ws.onmessage=e=>{
    if(ended||socket!==ws)return
    arm();status('Live updates')
    if(JSON.parse(e.data).changed)onChange()
   }
   ws.onclose=e=>{
    if(ended||socket!==ws)return
    clearTimeout(timeout)
    if(e.code===1008){status('Session unavailable');return}
    status('Reconnecting · polling')
    retry=setTimeout(open,2300)
   }
  }
  open()
  return ()=>{ended=true;clearTimeout(retry);clearTimeout(timeout);socket?.close()}
 }
 function stop(){
  gen++;clearTimeout(poll);unsubscribe?.();unsubscribe=null;data=null;selected=null
  dirty=false;pending=false;loading=false;again=false;mounted=false
 }
 function stats(){
  const {through,revision,metrics:m,worker,error,settings:s}=data
  const cards=[
   ['Event backlog',through==null?'—':n(revision-through),'Checkpoint '+(through??'…')+' / '+revision],
   ['P95 processing',metric(m.p95,' ms',2),m.batches?n(m.batches)+' recent batches':'No timed batches yet'],
   ['Last batch',metric(m.rate,' rev/s'),m.batch?n(m.batch)+' revisions · '+metric(m.ms,' ms',2):'Waiting for paper activity'],
   ['Score drift',metric(s.drift,' PSI',3),s.drift==null?'Needs 32 scores':s.drift>=.25?'Inspect the score distribution':'Compared with synthetic baseline']
  ]
  $('an-stats').innerHTML=`<div class="xr-stats">${cards.map(([k,v,h])=>`<div><small>${k}</small><strong>${v}</strong><small>${h}</small></div>`).join('')}</div>`
  $('an-health').innerHTML=error?notice(esc(error)):live()&&!worker?notice('The surveillance worker is stopped.'):''
  $('an-policy').textContent='Policy v'+data.active.version+' · '+s.model
 }
 function chart(s){
  if(!s.scores.length)return `<div class="an-empty"><h3>Building a baseline</h3>
   <p>${s.observed} of ${s.warmup} prior manual orders observed. Scoring starts with the next manual order after warm-up. Automated children and market flow are excluded.</p>
   <div class="an-track"><span style="width:${100*s.observed/s.warmup}%"></span></div></div>`
  const y=v=>160-1.4*v
  const x=i=>34+i*504/Math.max(1,s.scores.length-1)
  const points=s.scores.map((v,i)=>x(i)+','+y(v)).join(' ')
  return `<svg class="an-series" viewBox="0 0 555 187" role="img" aria-label="Last ${s.scores.length} order scores against current cutoff ${s.cutoff}">
   ${[0,25,50,75,100].map(k=>`<text x="1" y="${y(k)+4}">${k}</text><path d="M34 ${y(k)}h504" stroke="#23374b"/>`).join('')}
   <path d="M34 ${y(s.cutoff)}h504" stroke="#ffb964" stroke-dasharray="5 5"/>
   <polyline points="${points}" fill="none" stroke="#5cdcc4" stroke-width="2.5" stroke-linejoin="round"/>
   ${s.scores.map((v,i)=>`<circle cx="${x(i)}" cy="${y(v)}" r="${v>=s.cutoff?3.5:2.2}" fill="${v>=s.cutoff?'#ffb964':'#65dfc9'}"><title>Score ${v}</title></circle>`).join('')}
   <text x="34" y="181">Oldest</text><text x="500" y="181">Latest</text></svg>`
 }
 function scoring(){
  const s=data.settings
  $('an-plot').innerHTML=`<div class="row"><h2>Order anomaly scores</h2><small class="rt-warn">Current cutoff · ${s.cutoff}</small></div>
   ${chart(s)}
   <div class="an-totals"><span><b>${n(s.scored)}</b> orders scored</span><span><b>${n(s.hits)}</b> above or at their cutoff</span></div>
   <p class="s">Higher scores indicate unusual behaviour. The dashed line uses the current cutoff. Alerts are grouped by symbol for 60 seconds.</p>`
  $('an-graph').innerHTML=`<h2>Order transitions</h2><p class="s">Links between consecutive accepted orders in the last 32 manual submissions. Repeated changes of side can warrant review.</p>
   ${s.edges.length?s.edges.map(e=>`<div class="an-link"><span>${esc(e.source)}</span>
    <div><b>${e.count} →</b><div class="an-track"><span style="width:${100*e.count/s.edges[0].count}%"></span></div></div>
    <span>${esc(e.target)}</span><small>${e.reverse} back</small></div>`).join(''):'<small>Two accepted orders are needed for a link.</small>'}`
  const sample=s.latest.find(r=>r.revision===selected)||s.latest[0]
  if(!sample){$('an-detail').hidden=true;return}
  $('an-detail').hidden=false
  $('an-detail').innerHTML=`<div class="row"><h2>Decision evidence</h2>
   <select aria-label="Scored order" id="an-row">${s.latest.map(r=>opt(r.revision,'#'+r.revision+' · '+r.symbol+' · '+r.score,r.revision===sample.revision)).join('')}</select></div>
   <p>${badge(sample.hit?'Cutoff reached':'Below cutoff',sample.hit?'':'ok')} · ${esc(sample.symbol)} · ${esc(sample.side)} ${n(sample.qty)} ${sample.qty===1?'share':'shares'} · ${sample.accepted?'Accepted':'Rejected'} · ${stamp(sample.at)} IST</p>
   <small>Score ${sample.score} / 100 · Cutoff at decision ${sample.cutoff} · Prior median ${n(sample.graph.median_qty)} shares · Revisions ${sample.graph.revisions.join(', ')}</small>
   ${sample.reasons?explain(sample.reasons):`<div class="iq-facts">${Object.entries(sample.features).map(([name,v])=>`<span>${esc(name)} <b>${n(v,3)}</b></span>`).join('')}</div>`}`
  $('an-row').onchange=e=>{selected=Number(e.target.value);scoring()}
 }
 function compare(){
  const c=Number($('an-range').value),r=data.settings.sweep[c]
  $('an-cutoff').textContent=c
  $('an-compare').innerHTML=`<div class="an-pair"><div><small>Precision</small><b>${metric(r.precision,'%')}</b></div>
   <div><small>Recall</small><b>${metric(r.recall,'%')}</b></div></div>
   ${table(['Synthetic class','Flagged','Below cutoff'],[['Unusual',r.tp,r.fn],['Routine',r.fp,r.tn]])}
   <h3>Detected per scenario</h3>
   ${Object.entries({burst:'Activity burst',reversals:'Side reversals',rejects:'Rejected orders',size:'Size spike'}).map(([key,name])=>`<div class="an-meter"><span>${name}</span><div class="an-track"><span style="width:${100*r.groups[key]/30}%"></span></div><b>${r.groups[key]} / 30</b></div>`).join('')}
   <p class="s">The slider tests the model on 240 labelled synthetic sequences. It leaves active thresholds unchanged.</p>
   <h3>Independent size check</h3>
   ${table(['Fresh sample','Forest','Forest + size rule'],['size','normal'].map(k=>{
    const q=r.size_check[k]
    return [k==='size'?'Spikes detected':'Routine flagged',q.forest+' / '+q.count,q.combined+' / '+q.count]
   }))}
   <small>A separate rule checks for orders of at least 10 shares and six times prior median size. These 150 additional synthetic sequences use a different seed range. Real-world accuracy is unknown.</small>`
 }
 function policy(){
  const a=data.active,p=data.history.find(h=>h.status==='PENDING'),c=p?.config||a.config
  const can=live()&&accessDesk.can('risk'),own=p&&accessDesk.team()&&accessDesk.user()?.username===p.maker
  $('an-approval').innerHTML=`<div class="row"><h2>Detection policy</h2>${badge('Active v'+a.version,'ok')}</div>
   <p class="s">Effective from revision ${a.effective}. Changes apply to future decisions. ${accessDesk.team()?'A second authorised reviewer must decide.':'In personal mode you can review your own proposal.'}</p>
   <div class="iq-facts">${Object.entries(a.config).map(([k,v])=>`<span>${esc(k.replace('_',' '))} <b>${v}</b></span>`).join('')}</div>
   ${p?`<h3>Pending v${p.version} · ${esc(p.maker)}</h3><p>${esc(p.note)}</p>`:''}
   ${can||p?`<form class="rt-ticket" id="an-form"><fieldset ${p?'disabled':''}>
   ${input('Model cutoff','cutoff',c.cutoff,45,85)}
   ${input('Rejections in 60s','rejections',c.rejections,3,20)}
   ${input('Fast cancel · seconds','fast_seconds',c.fast_seconds,1,30)}
   ${input('Volume multiple','volume_multiple',c.volume_multiple,2,15)}
   </fieldset>${own?'<small>Waiting for a different reviewer.</small>':can?`<label>Decision note<textarea name="note" required minlength="5" maxlength="500" rows="2"></textarea></label>
   <div class="actions">${p?'<button type="submit" value="reject">Reject</button><button type="submit" value="approve" class="xr-accent">Approve policy</button>':'<button type="submit" value="propose" class="xr-accent">Propose change</button>'}</div>`:''}</form>`:''}
   <div role="status" id="an-feedback"></div>
   <details><summary>Policy history · latest 20</summary>${data.history.map(h=>`<div class="line">
    <strong>v${h.version} · ${esc(h.status)}</strong> · ${stamp(h.at)} IST
    <p>${esc(h.maker)} · ${esc(h.note)}</p>
    <small>${Object.entries(h.config).map(([k,v])=>esc(k)+' '+v).join(' · ')}</small>
    ${h.checker?`<p>${esc(h.checker)} · ${esc(h.reason)} · ${stamp(h.decision_at)} IST</p>`:''}</div>`).join('')||'<p>No changes yet.</p>'}</details>`
  const form=$('an-form')
  if(form&&can&&!own){
   form.oninput=()=>{dirty=true}
   form.onsubmit=e=>decide(e,p?.version||a.version)
  }
 }
 async function decide(e,version){
  e.preventDefault()
  if(pending||!live())return
  const g=gen,form=e.target,op=e.submitter.value
  const body={op,version,note:form.elements.note.value}
  if(op==='propose')body.config=Object.fromEntries(['cutoff','rejections','volume_multiple','fast_seconds'].map(k=>[k,Number(form.elements[k].value)]))
  pending=true
  const controls=form.querySelectorAll('button')
  controls.forEach(b=>b.disabled=true)
  try{
   const r=await request(api+'policy',body,data.csrf)
   if(!valid(g))return
   dirty=false;pending=false
   await refresh(true)
   if(valid(g))$('an-feedback').textContent='Policy v'+r.version+' · '+r.status
  }catch(err){if(valid(g))$('an-feedback').textContent=err.message}
  finally{if(valid(g)){pending=false;controls.forEach(b=>b.disabled=false)}}
 }
 async function verify(){
  const g=gen
  $('an-audit').disabled=true
  $('an-check').textContent='Replaying all committed paper decisions…'
  try{
   const a=await request(api+'audit')
   if(valid(g))$('an-check').innerHTML=a.ok?badge('Verified · '+a.cases+' cases at revision '+a.revision,'ok'):
    notice(a.through!==a.revision?'Monitoring is catching up. Run again when the backlog clears.':
    'Full replay differs from stored state. Review the ledger and case history. '+esc(a.mismatches.join(', ')))
  }catch(err){if(valid(g))$('an-check').textContent=err.message}
  finally{if(valid(g))$('an-audit').disabled=false}
 }
 function mount(){
  root().innerHTML=`<div class="row xr-top"><div class="actions"><i>${live()?'PAPER ACCOUNT':'TRAINING EXAMPLE'}</i>
   <small id="an-live"></small><small id="an-policy"></small></div>
   <div class="actions">${nav(43,'Trade surveillance')}${live()?'<button id="an-audit">Verify full replay</button>':''}</div></div>
   <div id="an-health" role="alert"></div><div id="an-check" role="status"></div><div id="an-stats"></div>
   <div class="an-grid"><section id="an-plot"></section><section id="an-graph"></section></div>
   <section id="an-detail" hidden></section>
   <div class="an-grid"><section><div class="row"><h2>Synthetic validation</h2><small>Test cutoff · <b id="an-cutoff"></b></small></div>
   <input type="range" id="an-range" aria-label="Test cutoff" min="45" max="85" value="${data.settings.cutoff}">
   <div id="an-compare"></div></section><section id="an-approval"></section></div>
   <section><h2>Model notes</h2><p class="s">Isolation Forest · ${data.settings.trees} trees · ${data.settings.training} simulated training sequences · Seed ${data.settings.seed}.
    The model uses order size relative to prior activity, submission frequency, rejection count, side changes and instrument count. A high score prompts review. It cannot establish fraud or identify counterparties.</p>
   <p class="s">PSI measures how far the recent score distribution has moved from the synthetic reference. Timing measures batch processing and excludes queueing. It is local to this worker.</p></section>${ops.preview()}`
  $('an-range').oninput=compare
  if(live())$('an-audit').onclick=verify
  compare()
 }
 async function refresh(force=false){
  if(loading){again=true;return}
  const g=gen
  clearTimeout(poll)
  loading=true
  try{
   const result=live()?await request(api+'model'):D.exchangeExample.intelligence.model
   if(!valid(g))return
   const prior=mounted?data:null
   data=result
   if(!prior)mount()
   if(prior&&JSON.stringify(prior.history)!==JSON.stringify(data.history)&&dirty&&!force){
    $('an-feedback').textContent='Policy changed. Reopen this tab to review the latest version.'
   }else if(!prior||force||(!dirty&&!pending&&JSON.stringify(prior.history)!==JSON.stringify(data.history)))policy()
   if(!prior||data.through!==prior.through||data.active.version!==prior.active.version){
    if(prior&&data.through!==prior.through)$('an-check').textContent=''
    scoring()
   }
   stats()
   mounted=true
  }catch(err){
   if(valid(g)){
    if(mounted)$('an-health').innerHTML=notice(esc(err.message))
    else root().innerHTML=box('Anomaly monitor unavailable',notice(esc(err.message))+nav(44,'Retry'))
   }
  }finally{
   if(valid(g)){
    loading=false
    if(live()){poll=setTimeout(()=>refresh(),again?100:6000);again=false}
   }
  }
 }
 async function start(){
  stop()
  const g=gen
  if(!live()&&!D.exchangeExample?.intelligence?.model){root().innerHTML=ops.launch();return}
  await refresh()
  if(valid(g)&&live())unsubscribe=listen(()=>refresh(),'an-live')
 }
 return {start,stop,view,listen,explain}
})()
