'use strict'
// Shared by the four research and post-trade pages. No credentials or statements
// are stored in browser storage or embedded in downloadable reports.
const ops=(()=>{
 const live=()=>!window.SNAPSHOT&&document.body.dataset.paperDesk==='true'
 const view=()=>`<div class="ops" id="ops-${tab}"><section role="status">Loading the local workspace…</section></div>`
 const cash=v=>Number.isFinite(v)?(v<0?'−₹':'₹')+(Math.abs(v)/100).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2}):'—'
 const pnl=v=>Number.isFinite(v)?`<span class="${v===0?'':v>0?'up':'down'}">${v>0?'+':v<0?'−':''}${cash(Math.abs(v))}</span>`:'—'
 const badge=(s,color='')=>`<span class="ops-badge ${color}">${esc(s)}</span>`
 const nav=(i,label)=>`<button type="button" data-tab="${i}">${label}</button>`
 const go=i=>document.querySelector('#nav [data-tab="'+i+'"]').click()
 const input=(label,name,value,min,max,step=1)=>`<label>${label}<input type="number" name="${name}" required min="${min}" max="${max}" step="${step}" value="${esc(value)}"></label>`
 const opt=(value,label,on)=>`<option value="${esc(value)}" ${on?'selected':''}>${esc(label)}</option>`
 const actions=body=>`<div class="actions">${body}</div>`
 const preview=()=>live()?'':notice('Read-only fictional example. Start <code>PaperDesk.cmd</code> to use your local data and save changes.')
 const launch=()=>box('Open Paper Desk','<p>Run <code>PaperDesk.cmd</code> and open <a href="http://127.0.0.1:8787/#'+deskRoutes[tab-14]+'">the local dashboard</a> to use this section.</p>')
 const retry=new Map()
 async function request(url,body,csrf){
  const post=body!==undefined, payload=post?JSON.stringify(body):undefined
  const prev=retry.get(url)
  const headers={}
  if(post){
   const key=prev&&prev.payload===payload?prev.key:crypto.randomUUID()
   retry.set(url,{payload,key})
   Object.assign(headers,{'Content-Type':'application/json','X-Edge-CSRF':csrf,'Idempotency-Key':key})
  }
  let response,result
  try{
   response=await fetch(url,{method:post?'POST':'GET',headers,body:payload,cache:'no-store'})
   result=await response.json()
  }catch{throw Error('Paper Desk is unreachable. Check the service and retry the same request.')}
  if(post&&response.status<500)retry.delete(url)
  if(!response.ok)throw Error(result.detail||'Request failed. Refresh this view and try again.')
  return result
 }
 function save(name,content,type){
  const url=URL.createObjectURL(new Blob([content],{type}))
  const a=document.createElement('a')
  a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
 }
 function warn(el,error){
  if(!el?.isConnected)return
  const message=el.querySelector('[role=alert]')||el
  message.innerHTML=`<div class="ops-error">${esc(error.message)} ${nav(tab,'Reload')}</div>`
  message.scrollIntoView({block:'nearest'})
 }
 return {live,view,cash,pnl,badge,nav,go,input,opt,actions,preview,launch,request,save,warn}
})()

const studyDesk=(()=>{
 const {live,view,cash,pnl,badge,nav,go,input,opt,actions,preview,launch,request,save,warn}=ops
 const api='/api/v1/experiments'
 const models={hold:'Day hold',breakout:'Opening range',trend:'Moving averages'}
 const active=x=>['queued','running','retry'].includes(x.status)
 const button=(label,key,value='',on=false)=>`<button type="button" data-study="${key}" data-value="${esc(value)}" class="${on?'active':''}">${label}</button>`
 const status=x=>badge(x.status,x.status==='completed'?'ok':x.status==='failed'?'bad':'')
 const tag=x=>badge(x.config.source==='demo'?'Fictional':'Scanner')
 const state={id:null,run:null,catalog:null,draft:null,panel:'Windows',audit:null}
 const root=()=>$('ops-'+tab)
 function selection(data){
  return {name:data.get('name').trim(),symbols:data.getAll('symbol'),source:data.get('source'),models:data.getAll('model'),
   train:+data.get('train'),test:+data.get('test'),quantity:+data.get('quantity'),
   settings:{capital:Math.round(+data.get('capital')*100),fee_bps:+data.get('fee'),slippage_bps:+data.get('slip'),
    latency:+data.get('delay'),participation_bps:Math.round(+data.get('volume')*100),loss_bps:Math.round(+data.get('loss')*100)}}
 }
 function dates(c){
  const catalog=state.catalog[c.source]
  return (catalog[c.symbols[0]]||[]).filter(d=>c.symbols.every(s=>catalog[s]?.includes(d)))
 }
 function plan(c){
  const days=dates(c), k=days.length, folds=c.test>0&&c.train>=2?Math.max(0,Math.floor((k-c.train)/c.test)):0
  const message=!c.symbols.length?'Select at least one stock.':!c.models.length?'Select a strategy family.':
   !folds?'Choose shorter windows or stocks with more common days.':''
  const submit=$('wf-submit')
  if(submit)submit.disabled=!!message||!state.catalog.worker
  const preview=$('wf-plan')
  if(!preview)return
  const axis=days.length?`<div class="row"><small>${days[0]}</small><small>${days.at(-1)}</small></div>`:''
  const bands=Array.from({length:folds},(_,i)=>{
   const a=i*c.test,b=a+c.train,e=b+c.test
   return `<div class="wf-window" title="Train ${days[a]} to ${days[b-1]} · test ${days[b]} to ${days[e-1]}"><small>${String(i+1).padStart(2,'0')}</small>
     <div style="grid-template-columns:repeat(${k},1fr)"><span style="grid-column:${a+1}/${b+1}"></span><span style="grid-column:${b+1}/${e+1}"></span></div></div>`
  }).join('')
  preview.innerHTML=`<div class="row"><h2>Rolling windows</h2>${badge(k+' common days')}</div>
   <div class="ops-metric">${folds*c.test} <small>test days across ${folds} windows</small></div>
   ${message?notice(message):`<div class="wf-bands">${bands}</div>${axis}
   <p class="ops-legend"><span>Training</span><span>Out of sample</span></p>
   <small>${k-c.train-folds*c.test} unused trailing days · ${cash(c.symbols.length*c.settings.capital)} starting capital</small>`}
   <p>Each stock selects the best net result on its training days. The next window tests that choice on unseen days.</p>`
 }
 function lab(){
  const cat=state.catalog
  const c=state.draft||{name:'Opening range vs moving averages',symbols:['RELIANCE','INFY','HDFCBANK'],source:'demo',
   train:10,test:5,quantity:10,models:['breakout','trend'],settings:cat.settings}
  const v=c.settings
  const choices=(name,items,chosen)=>items.map(([key,title,sub])=>`<label><input type="checkbox" name="${name}" value="${esc(key)}" ${chosen.includes(key)?'checked':''}><span>${esc(title)}<small>${esc(sub)}</small></span></label>`).join('')
  const body=`<form id="wf-config"><div class="ops-fields"><label>Experiment name<input name="name" value="${esc(c.name)}" maxlength="72" required></label>
   <label>Data source<select name="source">${opt('demo','Fictional · 30 days',c.source==='demo')}${opt('scanner','Scanner · '+cat.account,c.source==='scanner')}</select></label></div>
   <h3>Stocks</h3><div id="wf-universe" class="wf-select">${choices('symbol',Object.keys(cat.demo).map(s=>[s,s,'']),c.symbols)}</div>
   <h3>Strategy families</h3><div class="wf-select">${choices('model',[['hold','Day hold','One entry'],['breakout','Opening range','3, 6, 12 bars'],['trend','Moving averages','3/9, 5/15, 8/21']],c.models)}</div>
   <div class="ops-fields">${input('Training days','train',c.train,2,29)}${input('Test days','test',c.test,1,15)}${input('Shares per entry','quantity',c.quantity,1,100000)}</div>
   <details><summary>Capital, costs and risk limits</summary><div class="ops-fields">
    ${input('INR per stock','capital',v.capital/100,1000,10000000,.01)}${input('Fee · bp','fee',v.fee_bps,0,500)}${input('Slippage · bp','slip',v.slippage_bps,0,500)}
    ${input('Delay · bars','delay',v.latency,0,10)}${input('Prior volume · %','volume',v.participation_bps/100,.01,100,.01)}${input('Daily loss · %','loss',v.loss_bps/100,.01,100,.01)}
   </div></details>
   <p><small>Running saves the selected five-minute sessions, configuration and report to your local database. Only use data you can retain.</small></p>
   <div class="actions"><button class="ops-primary" id="wf-submit" type="submit">Run backtest →</button>${nav(20,'Experiments')}</div></form>`
  return `<div class="ops-top row"><small>Multi-stock · Intraday · 5 min · IST</small>${live()?actions(badge(cat.worker?'Worker ready':'Worker stopped',cat.worker?'ok':'bad')+button('Refresh dates','refresh')):''}</div>
   <div class="cols">${box('Walk-forward study',body)}<div><section id="wf-plan"></section>
   ${box('Simulation rules','<p>Each day starts flat with a fixed budget per stock. Orders can first fill at a later open. The final five opens are available for time exits.</p><small>The benchmark holds the same target quantity intraday with the same fees, liquidity caps and delay. Neither book compounds.</small>')}
   <div id="wf-source"></div></div></div>`
 }
 function updatePlan(){
  const form=$('wf-config')
  if(!form)return
  const c=selection(new FormData(form))
  state.draft=c
  const source=state.catalog[c.source]
  for(const item of form.querySelectorAll('[name=symbol]'))item.parentNode.querySelector('small').textContent=(source[item.value]?.length||0)+' days'
  $('wf-source').innerHTML=c.source==='scanner'&&!Object.keys(source).length?notice('No complete scanner sessions are loaded. Use the public or broker data source in Paper Desk, then refresh dates.'):''
  plan(c)
 }

 function chart(r){
  const d=r.days, start=r.summary.capital
  const a=[0,...d.map(x=>x.equity-start)], b=[0,...d.map(x=>x.benchmark_equity-start)]
  const lo=Math.min(...a,...b), hi=Math.max(...a,...b), span=hi-lo||1
  const x=i=>100*i/d.length,y=v=>12+182*(hi-v)/span
  const path=(points,color)=>`<polyline fill="none" stroke="${color}" vector-effect="non-scaling-stroke" stroke-width="2" points="${points.map((v,i)=>x(i)+','+y(v)).join(' ')}"/>`
  const rule=v=>`<path d="M0 ${y(v)}H100" vector-effect="non-scaling-stroke" stroke="#2a3b51"/>`
  return `<div class="row"><h2>Cumulative P&amp;L</h2><small>INR · out of sample</small></div>
   <div class="ops-legend"><span>Day hold</span><span>Selected rules</span></div>
   <div class="wf-chart"><svg viewBox="0 0 100 210" preserveAspectRatio="none" role="img" aria-label="Cumulative test profit versus holding the same stocks intraday">
   ${r.folds.map((f,i)=>i%2?'':`<rect x="${100*i/r.total_folds}" width="${100/r.total_folds}" y="0" height="210" fill="#162437"/>`).join('')}
   ${[hi,lo,0].map(rule).join('')}${path(b,'#84b6ff')}${path(a,'#63e6c9')}</svg>
   ${[...new Set([hi,lo,0])].filter(v=>v||!hi||!lo||Math.min(hi,-lo)/span>.14).map(v=>`<small style="top:${y(v)}px">${cash(v)}</small>`).join('')}
   </div><div class="wf-axis row"><small>${d[0].day}</small><small>${d.at(-1).day}</small></div>`
 }
 function windows(r){
  return r.folds.map(f=>`<details class="wf-fold" ${f.index===1?'open':''}><summary>Window ${f.index} · ${f.test_start} → ${f.test_end} &nbsp; ${pnl(f.pnl)}</summary>
    <p>Trained ${f.train_start} to ${f.train_end} · Day hold ${pnl(f.benchmark)} · Fees ${cash(f.fees)}</p>
    ${table(['Stock','Selected rule',...f.choices[0].scores.map(s=>esc(s.label))],
      f.choices.map(c=>[esc(c.symbol),esc(c.label),...c.scores.map(s=>s.label===c.label?`<strong>${pnl(s.pnl)}</strong>`:pnl(s.pnl))]))}
    <small>The table shows net training P&amp;L for each candidate. The heading shows the combined test result.</small></details>`).join('')
 }
 function daily(r){
  return table(['Day','Window','Net P&L','Day hold','Fees','Trades','Drawdown','Residual'],r.days.map(d=>[esc(d.day),d.fold,pnl(d.pnl),pnl(d.benchmark),cash(d.fees),d.trades,n(d.drawdown_pct,3)+'%',d.residual_qty]))
 }
 function fills(r){
  return table(['Date · IST','Stock','Rule','Side','Qty','Open','Price','Fee'],r.days.flatMap(d=>d.legs.flatMap(l=>l.executions.map(e=>[dt(e.time),esc(l.symbol),esc(l.label),esc(e.side),n(e.qty),cash(e.open),cash(e.price),cash(e.fee)]))),'No orders filled in the test periods.')
 }
 function audit(){
  const a=state.audit
  if(!a)return '<p>Rebuilding cash and holdings from every test execution…</p>'
  return `<div class="row">${badge(a.ok?'Matched':'Investigate',a.ok?'ok':'bad')}<small>${n(a.fills)} fills · P&amp;L difference ${pnl(a.difference)}</small></div>
   <p>Recalculated prices, fees and cash movements from the execution records. Any unclosed shares use the final mark. Paper Desk is unchanged.</p>
   ${a.errors.length?notice(a.errors.map(esc).join('<br>')):''}
   ${table(['Day','Stock','Fills','Cash change','Final mark value','Fees','Net P&L'],a.rows.map(x=>[esc(x.day),esc(x.symbol),x.fills,pnl(x.cash_delta),cash(x.marked),cash(x.fees),pnl(x.pnl)]))}`
 }
 function details(run){
  const cfg=run.config,s=cfg.settings
  return `<div class="ops-spec"><div>Stocks <strong>${cfg.symbols.map(esc).join(', ')}</strong></div>
   <div>Families <strong>${cfg.models.map(x=>models[x]).join(' · ')}</strong></div>
   <div>Train / test <strong>${cfg.train} / ${cfg.test} sessions</strong></div>
   <div>Daily budget <strong>${cash(s.capital)} per stock</strong></div>
   <div>Order / delay <strong>${n(cfg.quantity)} shares · ${s.latency} bars</strong></div>
   <div>Fee / slippage <strong>${s.fee_bps} / ${s.slippage_bps} bp</strong></div>
   <div>Participation / loss limit <strong>${n(s.participation_bps/100)}% / ${n(s.loss_bps/100)}%</strong></div>
   <div>Engine <strong>v${run.version} · ${n(run.attempts)} attempts · ${n(run.recoveries)} recoveries</strong></div></div>
   <details><summary>Frozen input and result fingerprints</summary><p>Input<br><code>${esc(run.digest)}</code></p><p>Report<br><code>${esc(run.report_digest)}</code></p></details>`
 }
 function reportView(run){
  const r=run.status==='completed'?run.report:null,s=r?.summary
  const buttons=live()&&accessDesk.can('research')?actions((active(run)?button('Cancel job','cancel'):button('Edit as new','edit'))+
    (['failed','cancelled'].includes(run.status)?button('Resume','retry'):'')+
    (run.status==='completed'?button('Rerun frozen data','rerun'):'')+button('Refresh','refresh')):''
  const top=`<div class="ops-top row"><div><div class="actions"><strong>#${run.id} · ${esc(run.name)}</strong>${tag(run)}${status(run)}</div>
    <small>${esc(run.first_day)} → ${esc(run.last_day)} · ${run.days} sessions · ${run.completed} / ${run.total} windows</small></div>${buttons}</div>`
  const parent=state.catalog.runs.find(x=>x.id===run.parent_id)
  const comparison=parent?.report_digest&&run.report_digest?notice(`Compared with #${parent.id} · ${parent.digest===run.digest&&parent.report_digest===run.report_digest?'Identical frozen inputs and results.':'One or more fingerprints differ.'}`):''
  if(!s)return top+box('Job progress',`<progress value="${run.completed}" max="${run.total}"></progress><p>${esc(run.error|| (active(run)?'The worker saves progress after each window. You can leave this page.':'Completed windows are retained. Resume to continue.'))}</p>${details(run)}`)
  const cards=tiles([tile('Net P&L',pnl(s.pnl),n(s.return_pct,3)+'% on starting capital'),tile('vs day hold',pnl(s.excess),'Benchmark '+cash(s.benchmark)),
   tile('Max drawdown',n(s.drawdown_pct,3)+'%','Daily closing equity'),tile('Trading costs',cash(s.fees+s.slippage),cash(s.fees)+' fees · rest slippage'),
   tile('Test days',s.test_days,s.winning_days+' positive · '+s.fills+' fills')])
  const panels={'Windows':()=>windows(r),'Daily returns':()=>daily(r),'Fills':()=>fills(r),'Reconcile':audit,'Configuration':()=>details(run)}
  return top+comparison+cards+(s.residual_qty?notice(n(s.residual_qty)+' unclosed shares across stock-days were marked at the close. These positions have no simulated exit.'):'')+
   `<div class="cols"><section>${chart(r)}</section><section><h2>Window results</h2><div class="wf-result">${r.folds.map(f=>`<div><span>W${f.index} · ${f.test_start.slice(5)} → ${f.test_end.slice(5)}</span>${pnl(f.pnl)}</div>`).join('')}</div>
    <p><small>${s.trades} filled entries · ${n(s.fills)} executions<br>${r.unused_days} trailing sessions excluded</small></p></section></div>
   <section><div class="row">${actions(Object.keys(panels).map(label=>button(label,'panel',label,label===state.panel)).join(''))}${button('Export JSON','export')}</div>
    <div id="wf-panel">${panels[state.panel]()}</div></section>`
 }
 function tracker(){
  const c=state.catalog
  const head=`<div class="ops-top row">${actions((live()&&accessDesk.can('research')?nav(19,'+ New study'):'')+(c.runs.length?`<select id="wf-run" aria-label="Experiment">${c.runs.map(x=>opt(x.id,'#'+x.id+' · '+x.name,state.id===x.id)).join('')}</select>`:'') )}
    <small>${live()?esc(c.storage)+' · '+(c.worker?'Worker ready':'Worker stopped'):'Fictional experiment'}</small></div>`
  if(!state.run)return head+box('No experiments yet','<p>Run a study in Backtesting lab to track its progress, review the selected parameters and inspect every test fill.</p>'+(accessDesk.can('research')?nav(19,'Set up backtest'):''))
  const runs=live()?box('Recent experiments',table(['Run','Status','Data','Stocks','Windows','Net P&L','Submitted · IST'],
   c.runs.map(x=>[button('#'+x.id+' · '+esc(x.name),'open',x.id,x.id===state.id),status(x),tag(x),x.config.symbols.length,x.completed+'/'+x.total,pnl(x.summary?.pnl),dt(x.created)]))):''
  return head+reportView(state.run)+runs
 }

 function show(el){
  if(!el.isConnected)return
  el.innerHTML='<div role="alert"></div>'+preview()+(tab===19?lab():tracker())
  if(tab===19){
   updatePlan()
   if(!live()){
    el.querySelectorAll('form input,form select,#wf-submit').forEach(x=>x.disabled=true)
    $('wf-submit').textContent='Offline example'
   }
  }
 }
 async function load(el){
  if(!el.isConnected||el.dataset.loading)return
  el.dataset.loading='1'
  try{
   if(!live()){
    if(!D.studyExample){el.innerHTML=launch();return}
    const x=D.studyExample
    state.catalog={runs:[x],demo:Object.fromEntries(x.config.symbols.map(s=>[s,x.calendar])),
     scanner:{},worker:false,settings:x.config.settings,account:'demo'}
    state.run=x;state.id=x.id;state.audit=x.audit;state.draft={...x.config,name:x.name}
   }else{
    const c=await request(api)
    if(!el.isConnected)return
    state.catalog=c
    if(tab===20){
     const id=c.runs.find(x=>x.id===state.id)?.id||c.runs[0]?.id
     const run=id?await request(api+'/'+id):null
     if(!el.isConnected)return
     state.id=id;state.run=run;state.audit=null
    }
   }
   show(el)
   if(tab===20&&state.run){
    if(state.panel==='Reconcile'&&state.run.status==='completed')await loadAudit(el)
    if(live()&&state.catalog.runs.some(active))setTimeout(()=>{if(el.isConnected&&!el.dataset.mutating)load(el)},1600)
   }
  }catch(e){warn(el,e)}
  finally{delete el.dataset.loading}
 }
 async function loadAudit(el){
  const run=state.run
  const a=live()?await request(api+'/'+run.id+'/audit'):run.audit
  if(el.isConnected&&run===state.run&&state.panel==='Reconcile'){
   state.audit=a
   $('wf-panel').innerHTML=audit()
  }
 }
 function start(){
  const el=root()
  el.addEventListener('change',e=>{
   if(e.target.id==='wf-run'){state.id=+e.target.value;state.panel='Windows';go(20)}
  })
  el.addEventListener('input',e=>{if(e.target.closest('#wf-config'))updatePlan()})
  el.addEventListener('submit',e=>{e.preventDefault();send(el,'new',selection(new FormData(e.target)))})
  el.addEventListener('click',async e=>{
   const b=e.target.closest('[data-study]')
   if(!b||el.dataset.mutating)return
   e.stopPropagation()
   const {study:key,value}=b.dataset
   try{
    if(key==='refresh')return go(tab)
    if(key==='open'){state.id=+value;state.panel='Windows';return go(20)}
    if(key==='edit'){state.draft={...state.run.config,name:state.run.name};return go(19)}
    if(key==='export')return save('experiment-'+state.id+'.json',JSON.stringify(state.run,null,2),'application/json')
    if(key==='panel'){
     state.panel=value;show(el)
     if(value==='Reconcile')await loadAudit(el)
     return
    }
    if(['retry','rerun','cancel'].includes(key))await send(el,key,{})
   }catch(error){warn(el,error)}
  })
  load(el)
 }
 async function send(el,key,body){
  if(!live()||el.dataset.mutating)return
  el.dataset.mutating='1'
  try{
   const path=key==='new'?'':'/'+state.id+'/'+key
   const x=await request(api+path,body,state.catalog.csrf)
   if(!el.isConnected)return
   state.id=x.id;state.panel='Windows'
   go(20)
  }catch(error){warn(el,error)}
  finally{delete el.dataset.mutating}
 }
 return {view,start}
})()
