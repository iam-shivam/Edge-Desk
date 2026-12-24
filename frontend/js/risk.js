'use strict'
// Risk portfolios stay on their separate, local API. The dashboard state
// and saved HTML contain only precomputed fictional reports.
const riskDesk=(()=>{
 const base='/api/v1/risk'
 const ui={overview:null,example:0,item:null,pane:'Report',draft:null,dead:false,
    error:'',message:'',busy:false,pending:null,ticket:0,polling:false}
 const enabled=()=>!window.SNAPSHOT&&document.body.dataset.paperDesk==='true'
 const canWrite=()=>enabled()&&accessDesk.can('risk')
 const writes=new Set(['new','paper','strategy','replay','edit','update','retry','add','remove'])
 const active=()=>tab===17&&$('risk-desk')
 const selected=()=>ui.item||D.riskExamples?.[ui.example]
 const button=(label,action,value='',on=false)=>writes.has(action)&&!canWrite()?'':`<button type="button" data-rx="${action}" data-value="${esc(value)}" class="${on?'active':''}">${label}</button>`
 const badge=(s,label=s)=>`<span class="rx-state ${s==='done'?'good':s==='dead'?'bad':''}">${esc(label)}</span>`
 const pnl=v=>Number.isFinite(v)?`<span class="${v<0?'down':v>0?'up':''}">${v<0?'−':v>0?'+':''}${money(Math.abs(v))}</span>`:'—'
 const sign=v=>v>0?'+'+n(v,3):n(v,3)
 const shockLabel=s=>`${sign(s.spot_pct)}% spot · ${sign(s.iv_pp)} pp IV · ${n(s.days,3)} d`
 const latest=()=>ui.overview?.portfolios.find(x=>x.portfolio_id===ui.item?.portfolio_id)
 const positionName=p=>p.kind==='EQ'?esc(p.symbol):`${esc(p.symbol)} ${n(p.strike)} ${esc(p.kind)}<br><small>${esc(p.expiry)} · ${qPct(p.iv,3)} IV</small>`
 const actives=new Set(['running','queued','retry'])
 const renderBody=()=>{if(active())$('risk-desk').innerHTML=body()}
 function notify(msg){
   ui.error=msg
   const el=$('rx-notice')
   if(el){el.textContent=msg;el.className='down'}
 }
 function header(){
   const o=ui.overview
   const worker=o?`<div class="rx-health">${o.worker?badge('done','Worker online'):badge('dead','Worker offline')} ${esc(o.storage)} · ${esc(o.source)}</div>`:''
   return `<div class="row rx-toolbar"><div class="actions">${['Report','Positions','Jobs'].filter(v=>v!=='Jobs'||enabled()).map(v=>button(v,'pane',v,ui.pane===v&&!ui.draft)).join('')}</div>
   ${enabled()?worker:'<small>Fictional examples · Start PaperDesk.cmd to save portfolios and run jobs.</small>'}</div>`
 }
 function picker(){
   const items=(ui.overview?.portfolios||[]).map(p=>`<option value="p${p.portfolio_id}" ${ui.item?.portfolio_id===p.portfolio_id?'selected':''}>${esc(p.name)} · #${p.portfolio_id}</option>`)
   const demos=(D.riskExamples||[]).map((s,i)=>`<option value="e${i}" ${!ui.item&&ui.example===i?'selected':''}>Example · ${esc(s.name)}</option>`)
   const item=ui.item,head=latest()
   const nav=item?`<div class="actions">${item.version>1?button('←','version',item.version-1):''}<small>v${item.version} of ${head?.version||item.version}</small>${item.version<head?.version?button('→','version',item.version+1)+button('Latest','version',head.version):''}</div>`:''
   return `<div class="rx-pick row"><div class="actions"><select id="rx-picker" aria-label="Portfolio">${items.concat(demos).join('')}</select>${nav}</div>
   ${enabled()?`<div class="actions">${button('+ Equity portfolio','new')}${button('Use paper holdings','paper')}${button('Option strategy →','strategy')}</div>`:''}</div>`
 }
 function summary(item){
   const d=item.payload
   const label=item.job_id?`#${item.portfolio_id} · v${item.version} · job ${item.job_id}`:'EXAMPLE'
   const controls=item.portfolio_id&&item.version===latest()?.version?`<div class="actions">${button('Run new scenario','replay')}${d.origin==='manual'?button('Edit holdings','edit'):d.origin==='paper'?button('Refresh holdings','update'):''}</div>`:''
   return `<div class="row rx-caption"><div><span class="cap">${label}</span> ${badge(item.status)}
     <small>${esc(d.source)} · ${dt(d.as_of)} IST${d.paper_revision!=null?' · paper revision '+d.paper_revision:''}${d.replay_of?' · replay of v'+d.replay_of:''}</small></div>${controls}</div>`
 }
 function scenarioGrid(item){
   const r=item.report,hasOptions=item.payload.positions.some(x=>x.kind!=='EQ')
   const rows=[]
   const labels=hasOptions?['−5 pp IV','IV unchanged','+5 pp IV']:['Position P&L','Change in NAV']
   for(let i=0;i<15;i+=3){
     const values=r.grid.slice(i,i+3),mid=values[1]
     const cell=v=>v.error?`<span title="${esc(v.error)}">—</span>`:pnl(v.pnl)
     rows.push([`<strong>${sign(mid.spot_pct)}%</strong>`,...(hasOptions?values.map(cell):[cell(mid),pct(mid.pct)])])
   }
   const s=r.scenario
   return box('Instant stress test',`<div class="rx-grid">${table(['Spot',...labels],rows)}</div>
     <div class="rx-scenario"><small>Selected scenario · ${shockLabel(s)}</small><div class="row">
     ${s.error?notice(esc(s.error)):`<strong>${pnl(s.pnl)}</strong> ${pct(s.pct)} <small>NAV ${money(s.nav)}</small>`}</div></div>
     <small>All spots move together. ${hasOptions?'The grid changes IV in percentage points with time held fixed.':'Only the spot shock affects equities.'}</small>`)
 }
 function historical(h){
   const tail=table(['Confidence','1-day VaR','Expected shortfall'],[['95%',money(h.var95),money(h.es95)],['99%',money(h.var99),money(h.es99)]])
   const when=`${dt(h.start)} → ${dt(h.end)} · ${esc(h.source)}`
   const curve=h.curve?.length?qPlot({series:[{color:'#ff91a1',data:h.curve.map(x=>-x)}],labels:[h.start,h.end],marks:[0],title:'Hypothetical drawdown from the running high in percent'}):notice('No positive starting value for drawdown.')
   return `<div class="cols">${box('Drawdown · % below prior high',`<small>${when}</small>`+curve+
     `<small>${h.peak?'Largest decline from '+dt(h.peak)+' to '+dt(h.trough)+'. ':''}Fixed shares rebased to the saved marks, plus cash less costs.</small>`)}
     ${box('One-day loss estimates',tail+`<p>${h.sessions} joint daily moves applied to current holdings. Positive amounts are losses.</p>
     <small>Expected shortfall averages the worst 5% or 1% of outcomes, including a fraction of the boundary observation. The 99% estimate depends on very few days.</small>`)}</div>`
 }
 function exposures(r){
   return box('Gross exposure by underlying',r.concentration.map(row=>`<div class="rx-weight"><div class="row"><strong>${esc(row.symbol)}</strong><span>${money(row.gross_value)} &nbsp; <b>${qPct(row.pct,1)}</b></span></div><div><span style="width:${row.pct??0}%"></span></div></div>`).join('')+
   '<small>Weights use absolute marked values, excluding cash. Short legs count toward gross exposure.</small>')
 }
 function greeks(r){
   return box('Net sensitivities by underlying',table(['Asset','Delta','Gamma','Theta / day','Vega / pp','Rho / pp'],
   arr(r.greeks).map(([s,g])=>[esc(s),n(g.delta,4),n(g.gamma,7),n(g.theta,4),n(g.vega,4),n(g.rho,4)]))+
   '<p>Delta and gamma use a ₹1 move in the respective underlying. Vega and rho use one percentage point. Shares contribute only to delta.</p>')
 }
 function reports(item){
   const r=item.report,d=item.payload
   if(!r)return box('Risk calculation',`<p>${esc(item.error||'This version has been saved. Waiting for the background worker.')}</p>`+
     (item.status==='dead'?button('Retry failed job','retry',item.job_id):'')+button('View jobs','pane','Jobs'))
   if(ui.pane==='Positions'){
     const grid=table(['Position','Units','Entry ₹','Spot ₹','Mark ₹','Value ₹','Open P&L','Shock P&L'],r.positions.map((p,i)=>[positionName(d.positions[i]),
       n(p.units,0),n(d.positions[i].entry,4),n(d.positions[i].spot,4),n(p.mark,4),n(p.value),pnl(p.pnl),pnl(p.impact)]))
     const opts=d.positions.filter(p=>p.kind!=='EQ')
     return box('Attribution · '+shockLabel(d.shock),grid+`<p>Uninvested cash ${money(d.cash)} · one-time costs ${money(d.costs)} · open P&L after costs ${pnl(r.unrealized)}. Each shock contribution is relative to its base mark.</p>`+
       (d.open_orders?notice('Only filled positions are included. Cash includes any amount reserved for open orders.'):''))
       +greeks(r)+(opts.length?box('Saved option inputs',table(['Contract','Days','Annual IV','Rate','Yield'],opts.map(p=>[positionName(p),n(p.days,5),qPct(p.iv,5),qPct(p.rate),qPct(p.dividend)]))+
       '<small>European pricing with continuous yield and ACT/365. Signed units include the selected multiplier.</small>'):'')
   }
   const h=r.history
   const cards=[tile('Portfolio NAV',money(r.nav),'Cash + net marks − costs'),tile('Open P&L',pnl(r.unrealized),'After one-time costs')]
   if(h.available)cards.push(tile('95% VaR',money(h.var95),'One-day loss · historical'),tile('95% expected shortfall',money(h.es95),'Mean loss in the worst 5%'),tile('Max drawdown',qPct(h.drawdown_pct),'Hypothetical path'))
   else cards.push(tile('Gross exposure',money(r.gross_value),'Absolute marked values'),tile('Shock P&L',pnl(r.scenario.pnl),'Relative to base NAV'))
   const impacts=r.positions.map((p,i)=>[positionName(d.positions[i]),pnl(p.impact)])
   const right=h.available?exposures(r):box('Scenario attribution',table(['Position','Shock P&L'],impacts)+`<p>${esc(h.reason)}</p>`)
   return tiles(cards)+r.warnings.map(m=>notice(esc(m))).join('')+
     `<div class="half">${scenarioGrid(item)}${right}</div>`+(h.available?historical(h):greeks(r)+exposures(r))
 }
 function jobs(){
   const o=ui.overview
   if(!o)return notice('Connecting to the risk worker…')
   const m=o.metrics
   const cards=tiles([tile('Waiting',n(m.queued),'Queued for calculation'),tile('Running',n(m.running),`Oldest pending · ${n(m.oldest_pending_seconds)} s`),
     tile('Retrying',n(m.retry),`${n(m.retries)} retries scheduled`),tile('Dead letters',n(m.dead),'Manual retry available'),
     tile('Completed',n(m.done),`${n(m.recoveries)} expired leases recovered`)])
   const rows=o.jobs.map(j=>[button('#'+j.job_id,'job',j.portfolio_id+':'+j.version),esc(j.name)+' · v'+j.version,badge(j.status),j.attempts,j.retries,j.recoveries,
     esc(j.updated_at.slice(0,19).replace('T',' ')),j.status==='dead'?button('Retry','retry',j.job_id):esc(j.error||'')])
   return cards+box('Risk jobs',`<div class="actions">${button('Recent','filter','all',!ui.dead)}${button('Failed only','filter','dead',ui.dead)}${button('Refresh','refresh')}</div>`+
   table(['Job','Portfolio','State','Attempts','Retries','Recovered','Updated · IST','Action / note'],rows,'No matching jobs.')+
   '<p>Most recent 50 matching jobs. Open a job to see its exact portfolio version. Workers retry failures twice, then hold them for manual review. A crashed worker’s lease expires after 30 seconds.</p>')
 }
 function number(name,label,value,min=0,max=1e12,step='any'){
   return `<label>${label}<input name="${name}" required type="number" min="${min}" max="${max}" step="${step}" value="${esc(value)}"></label>`
 }
 function editor(){
   const d=ui.draft,s=d.shock
   const fixed=d.origin==='paper'||d.origin==='replay'
   const opt=d.positions.some(p=>p.kind!=='EQ')
   const symbols=ui.overview?.symbols||Object.keys(D.quant?.vol_models||{})
   const fields=d.positions.map((p,i)=>{
     if(fixed||p.kind!=='EQ')return `<div class="row rx-leg"><strong>${positionName(p)}</strong><span>${n(p.units)} units</span> <span>Entry ${money(p.entry)}</span> <span>Spot ${money(p.spot)}</span></div>`
     return `<div class="rx-inputs rx-leg" data-rx-idx="${i}"><label>Stock<select name="symbol">${symbols.map(x=>`<option ${x===p.symbol?'selected':''}>${esc(x)}</option>`).join('')}</select></label>
     ${number('units','Shares',p.units,1,1e6,1)}${number('entry','Entry ₹',p.entry,0,1e8)}${number('spot','Mark ₹',p.spot,.000001,1e8)}
     ${d.positions.length>1?button('Remove','remove',i):''}</div>`
   }).join('')
   const source=d.origin==='replay'?`This reuses v${d.expected_version} prices, quantities and history.`:d.origin==='paper'?`Paper revision ${d.paper_revision}. Filled positions only. Cash includes any open order reserves.`:
     opt?`${esc(d.quote_source)} · ${dt(d.as_of)} IST. Signed units include the multiplier. Marks use saved IVs. Verify imported inputs and enter cash after premiums.`:
     'Manual marks in rupees. Historical risk uses 253 aligned daily closes when available. Demo mode uses fictional history.'
   return box(d.portfolio_id?'Save version '+(d.expected_version+1):'New risk portfolio',`<form id="rx-editor">
    <div class="rx-inputs"><label>Portfolio name<input name="name" maxlength="64" required value="${esc(d.name)}"></label>
    ${fixed?`<p>Cash ${money(d.cash)} · Costs ${money(d.costs)}</p>`:number('cash','Uninvested cash ₹',d.cash)+number('costs','Total costs ₹',d.costs)}</div>
    <p>${source}</p>${fields}
    ${!fixed&&d.positions.length<12?button('+ Add stock','add'):''}
    <h3>Scenario assumptions</h3>
    <div class="rx-inputs">${number('spot_pct','All spots · % change',s.spot_pct,-99,500)}${opt?number('iv_pp','IV · percentage points',s.iv_pp,-100,500)+number('days','Calendar days forward',s.days,0,3650):''}</div>
    <p>Saving stores this snapshot and report locally. No trades are placed. Previous versions remain available.</p>
    <div class="actions"><button type="submit" class="active">Save & calculate</button>${button('Cancel','cancel')}</div>
    <div id="rx-notice" class="down" role="alert">${esc(ui.error)}</div></form>`)
 }
 function body(){
   if(ui.draft)return editor()
   const item=selected()
   const status=`<div id="rx-notice" role="status" class="${ui.error?'down':'up'}">${esc(ui.error||ui.message)}</div>`
   return header()+status+(ui.pane==='Jobs'?jobs():picker()+(item?summary(item)+reports(item):notice('Loading portfolio examples…')))
 }
 function view(){return `<div id="risk-desk">${body()}</div>`}
 function sync(){
   const form=$('rx-editor'),d=ui.draft
   if(!form||!d)return
   d.name=form.elements.namedItem('name').value
   for(const key of ['cash','costs','spot_pct','iv_pp','days']){
     const field=form.elements.namedItem(key)
     if(field)(key in d.shock?d.shock:d)[key]=field.value===''?'':field.valueAsNumber
   }
   for(const row of form.querySelectorAll('[data-rx-idx]')){
     const leg=d.positions[+row.dataset.rxIdx]
     for(const field of row.querySelectorAll('input,select')){
       leg[field.name]=field.type==='number'&&field.value!==''?field.valueAsNumber:field.value
     }
   }
 }
 async function api(path='',payload,key){
   const opts={cache:'no-store'}
   if(payload){
     opts.method='POST'
     opts.headers={'Content-Type':'application/json','X-Edge-CSRF':ui.overview.csrf}
     if(key)opts.headers['Idempotency-Key']=key
     opts.body=JSON.stringify(payload)
   }
   const res=await fetch(base+path,opts)
   const value=await res.json()
   if(!res.ok)throw Error(value.detail||'Risk service unavailable.')
   return value
 }
 const getOverview=()=>api(ui.dead?'?dead_only=true':'')
 const getItem=(id,v)=>api('/portfolios/'+id+(v?'?version='+v:''))
 function again(){
   if(ui.item&&actives.has(ui.item.status))setTimeout(()=>{if(active())refresh()},900)
 }
 async function refresh(){
   if(!active()||ui.draft)return
   if(!enabled()){if(!$('rx-picker')?.options.length)renderBody();return}
   if(ui.busy||ui.polling)return
   const ticket=ui.ticket
   ui.polling=true
   try{
     const o=await getOverview()
     if(ticket!==ui.ticket||!active())return
     const init=!ui.overview,prev=ui.item
     let item=prev
     if(init&&!prev&&o.portfolios.length)item=await getItem(o.portfolios[0].portfolio_id)
     else if(prev&&actives.has(prev.status))item=await getItem(prev.portfolio_id,prev.version)
     if(ticket!==ui.ticket||!active())return
     const dirty=init||prev!==item||JSON.stringify(ui.overview)!==JSON.stringify(o)||!$('rx-picker')?.options.length
     ui.overview=o
     ui.item=item
     if(ui.error==='Worker connection interrupted. Retrying…')ui.error=''
     if(dirty)renderBody()
     again()
   }catch{if(ticket===ui.ticket)notify('Worker connection interrupted. Retrying…')}
   finally{ui.polling=false}
 }
 async function open(id,version){
   const ticket=++ui.ticket
   const item=await getItem(id,version)
   if(ticket!==ui.ticket)return
   ui.pane='Report';ui.item=item
   renderBody();again()
 }
 function draft(data){
   ++ui.ticket
   ui.error=ui.message=''
   ui.draft={expected_version:0,shock:{spot_pct:-5,iv_pp:0,days:0},...data}
   ui.pending=null
   renderBody()
 }
 function openEditor(){
   if(!canWrite()||ui.busy)return false
   const target=$('nav').querySelector('[data-tab="17"]')
   if(!target)return false
   target.click()
   return !!active()
 }
 function strategy(data){
   if(!openEditor())return
   ui.draft=null
   draft({...data,shock:{spot_pct:-3,iv_pp:5,days:1}})
 }
 function revision(){
   return {portfolio_id:ui.item.portfolio_id,expected_version:ui.item.version,name:ui.item.name,
     shock:{...ui.item.payload.shock}}
 }
 function equity(symbol){
   const price=D.quant?.risk_history?.prices?.[symbol]?.at(-1)
   const mark=price?+price.toFixed(2):''
   return {symbol,kind:'EQ',entry:mark,spot:mark,units:1}
 }
 async function paper(update=false){
   const ticket=++ui.ticket
   const response=await fetch('/api/v1/paper',{cache:'no-store'})
   if(!response.ok)throw Error('Paper account is unavailable.')
   const data=await response.json()
   if(ticket!==ui.ticket)return
   const a=data.account
   if(!a.positions.length)throw Error('There are no filled paper positions. Open Paper desk and fill a simulated order first.')
   draft({origin:'paper',paper_revision:data.revision,name:'Paper holdings',cash:a.summary.cash/100,costs:0,
     positions:a.positions.map(p=>({symbol:p.symbol,kind:'EQ',entry:p.cost/(100*p.qty),spot:p.price/100,units:p.qty})),
     ...(update?revision():{})})
 }
 function bodyFor(d){
   const b={origin:d.origin,expected_version:d.expected_version,name:d.name,shock:d.shock}
   if(d.portfolio_id)b.portfolio_id=d.portfolio_id
   if(d.origin==='paper')b.paper_revision=d.paper_revision
   if(['manual','strategy'].includes(d.origin))Object.assign(b,{cash:d.cash,costs:d.costs,positions:d.positions})
   if(d.origin==='strategy')Object.assign(b,{as_of:d.as_of,quote_source:d.quote_source})
   return b
 }
 async function send(retryId){
   if(ui.busy||!canWrite())return
   sync()
   const data=retryId?{job_id:retryId}:bodyFor(ui.draft)
   const text=JSON.stringify(data)
   if(ui.pending?.text!==text)ui.pending={text,key:crypto.randomUUID()}
   ui.busy=true
   ++ui.ticket
   $('risk-desk').querySelectorAll('button,input,select').forEach(x=>x.disabled=true)
   try{
     ui.overview=await getOverview()
     const saved=await api(retryId?'/retry':'/portfolios',data,retryId?null:ui.pending.key)
     ui.dead=false
     const [o,item]=await Promise.all([getOverview(),getItem(saved.portfolio_id,saved.version)])
     Object.assign(ui,{overview:o,item,example:0,pane:'Report',draft:null,error:'',pending:null,message:`Saved · ${item.name} · version ${item.version}`})
     renderBody();again()
   }catch(err){
     notify(err.message+' Check the inputs or retry the same request.')
   }finally{
     ui.busy=false
     if(active())$('risk-desk').querySelectorAll('button,input,select').forEach(x=>x.disabled=false)
   }
 }
 async function action(key,value){
   if(ui.busy||(writes.has(key)&&!canWrite()))return
   ++ui.ticket
   ui.error=ui.message=''
   if(key==='pane'){ui.pane=value;ui.dead=false;if(value==='Jobs')ui.overview=await getOverview()}
   if(key==='refresh'||key==='filter'){if(key==='filter')ui.dead=value==='dead';ui.overview=await getOverview()}
   if(key==='job')return open(...value.split(':').map(Number))
   if(key==='version')return open(ui.item.portfolio_id,+value)
   if(key==='cancel'){ui.draft=null;ui.pending=null;ui.pane='Report'}
   if(key==='retry')return send(+value)
   if(key==='strategy'){
     dx.view='Strategy payoff'
     $('nav').querySelector('[data-tab="16"]')?.click();return
   }
   if(key==='paper'||key==='update')return paper(key==='update')
   if(key==='new'){
     if(!ui.overview)ui.overview=await getOverview()
     return draft({origin:'manual',name:'Equity portfolio',positions:[equity(ui.overview.symbols[0])],cash:0,costs:0})
   }
   if(key==='edit'||key==='replay'){
     const d=ui.item.payload
     return draft({...revision(),origin:key==='edit'?'manual':'replay',cash:d.cash,costs:d.costs,positions:structuredClone(d.positions)})
   }
   if(key==='remove'||key==='add'){
     sync()
     if(!ui.overview)ui.overview=await getOverview()
     const ps=ui.draft.positions
     if(key==='remove')ps.splice(+value,1)
     else ps.push(equity(ui.overview.symbols.find(s=>!ps.some(p=>p.symbol===s))||ui.overview.symbols[0]))
   }
   renderBody()
 }
 document.addEventListener('click',e=>{
   const b=e.target.closest('button[data-rx],button[data-risk-paper]')
   if(!b)return
   e.preventDefault();e.stopPropagation()
   if(b.hasAttribute('data-risk-paper')){
     if(!openEditor())return
     action('paper').catch(err=>notify(err.message));return
   }
   action(b.dataset.rx,b.dataset.value).catch(err=>notify(err.message))
 },true)
 document.addEventListener('change',e=>{
   const el=e.target
   if(el.id==='rx-picker'){
     ++ui.ticket
     ui.message=ui.error=''
     if(el.value[0]==='p')open(+el.value.slice(1)).catch(err=>notify(err.message))
     else{ui.item=null;ui.example=+el.value.slice(1);renderBody()}
   }
   if(el.matches('#rx-editor select[name=symbol]')){
     const row=el.closest('[data-rx-idx]'),leg=equity(el.value)
     row.querySelector('[name=entry]').value=leg.entry
     row.querySelector('[name=spot]').value=leg.spot
     sync()
   }
 })
 document.addEventListener('input',e=>{if(e.target.closest('#rx-editor'))sync()})
 document.addEventListener('submit',e=>{if(e.target.id==='rx-editor'){e.preventDefault();send().catch(err=>notify(err.message))}})
 return {view,refresh,strategy,enabled,canWrite}
})()
