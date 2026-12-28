'use strict'
// Paper instructions and isolated comparison runs have distinct endpoints and buttons.
const algorithmDesk=(()=>{
 const api='/api/v1/paper/algorithms',root=()=>$('ops-'+tab),live=()=>ops.live()
 const strategies={TWAP:'Spread shares evenly across time.',VWAP:'Weight slices by prior simulated flow. A new book uses a synthetic U-curve.',
  POV:'Limit cumulative fills to a share of observed external volume.',ICEBERG:'Release capped IOC clips. The reserve stays off the book.',
  ADAPTIVE:'Size clips to the best eligible quote. The final slice tries the remainder.'}
 const active=p=>['OPEN','PARTIAL'].includes(p.status)
 const cash=ops.cash, half=x=>Number.isFinite(x)?'₹'+(x/200).toLocaleString('en-IN',{minimumFractionDigits:2,maximumFractionDigits:3}):'—'
 const bp=x=>Number.isFinite(x)?(x>0?'+':'')+n(x,2)+' bp':'—'
 const time=t=>t?esc(t.slice(11,19)):'—'
 const color=x=>x>0?'down':x<0?'up':''
 const button=(action,text,cls='')=>`<button type="button" data-algo="${action}" class="${cls}">${text}</button>`
 const stat=(title,value,detail)=>`<div><small>${title}</small><strong>${value}</strong><small>${detail}</small></div>`
 let symbol='RELIANCE',doc,draft,selected,comparison,choice='TWAP',gen=0,timer,waiting=false
 const comparing=()=>tab===40
 const view=()=>`<div id="ops-${tab}" class="xr alg"><section role="status">Loading the paper account…</section></div>`
 function stop(){gen++;clearTimeout(timer)}
 function select(s){if(s!==symbol){symbol=s;draft=null;selected=null;comparison=null}}
 const valid=g=>g===gen&&[39,40].includes(tab)&&root()?.isConnected
 const price=side=>Math.max(1,Math.min(100000000,doc.anchor+(side==='BUY'?50:-50)))
 function ticket(){
  if(!live())return ops.preview()
  if(!comparing()&&!accessDesk.can('trade'))return notice('Read-only access. A trader can start and manage schedules.')
  const d=draft
  const field=(label,key,min,max)=>ops.input(label,key,d[key],min,max)
  const selectField=(name,label,items)=>`<label>${label}<select name="${name}">${items.map(([v,l])=>ops.opt(v,l,d[name]===v)).join('')}</select></label>`
  return `<form id="al-ticket"><div class="al-fields">
    ${selectField('side','Side',[['BUY','Buy'],['SELL','Sell']])}
    ${field('Shares','qty',1,1000000)}
    ${ops.input('Limit ₹','limit',(d.price/100).toFixed(2),0.01,1000000,0.01)}
    ${comparing()?selectField('path','Market path',[['FLAT','Flat'],['RISE','Rising'],['FALL','Falling']]):
    selectField('strategy','Strategy',Object.keys(strategies).map(k=>[k,k]))}
    ${field('Intervals','slots',2,60)}${field('Seconds each','interval',1,3600)}
    ${field('POV cap %','participation',1,100)}${field('Iceberg clip','clip',1,1000000)}
   </div>
   <p id="al-explain"></p>
   <div id="al-estimate"></div>
   <button class="xr-accent" id="al-go" type="submit">${comparing()?'Run comparison':'Start paper order'}</button>
   <small>${comparing()?'Isolated simulation · no account changes':'Limit IOC children · paper only'}</small>
  </form>`
 }
 function inputs(){
  const form=$('al-ticket')
  if(!form)return
  const f=form.elements
  const strategy=comparing()?draft.strategy:f.strategy.value
  const d={symbol,side:f.side.value,qty:+f.qty.value,strategy,price:Math.round(+f.limit.value*100),
   interval:+f.interval.value,slots:+f.slots.value,participation:+f.participation.value,clip:+f.clip.value}
  for(const [name,enabled] of [['participation',strategy==='POV'],['clip',strategy==='ICEBERG']]){
   f[name].disabled=f[name].parentElement.hidden=!comparing()&&!enabled
  }
  $('al-explain').textContent=comparing()?'Compare six methods with one price limit and the same market path.':strategies[strategy]
  $('al-estimate').innerHTML=`<div class="row"><small>Limit value</small><b>${cash(d.qty*d.price)}</b></div>
   <div class="row"><small>Duration</small><b>${n(d.interval*d.slots)} s</b></div>`
  if(!comparing()){
   const warning=doc.halted?'Trading is halted.':d.qty*d.price>doc.max_order?'Above the order limit.':
    d.side==='SELL'&&d.qty>doc.shares?'Insufficient available shares.':d.side==='BUY'&&d.qty*d.price>doc.available?'Insufficient available cash.':''
   $('al-go').disabled=!!warning||waiting
   if(warning)$('al-estimate').innerHTML+=`<p class="down">${warning}</p>`
  }
  draft={...d,path:f.path?.value||draft.path}
  return d
 }
 function curve(p){
  const x=i=>34+452*i/p.slots,y=v=>150-128*v/p.qty
  const path=field=>['M34 150',...p.timeline.map(r=>`H${x(r.slot)}V${y(r[field])}`)].join(' ')
  const plan=p.strategy==='IMMEDIATE'?path('target')+'H486':path('target')
  const grid=[0,.5,1].map(m=>`<path d="M34 ${y(m*p.qty)}H486" stroke="#29394e"/><text x="27" y="${y(m*p.qty)+4}" text-anchor="end">${n(p.qty*m)}</text>`).join('')
  const done=path('cumulative')+(p.strategy==='IMMEDIATE'?'H486':'')
  const planned=p.strategy==='TWAP'||p.strategy==='VWAP'||p.strategy==='ICEBERG'||p.strategy==='ADAPTIVE'
  const future=planned?Array.from({length:p.slots-p.index},(_,i)=>{
   const k=p.index+i+1
   let t=Math.floor(p.qty*k/p.slots)
   if(p.strategy==='ICEBERG')t=Math.min(p.qty,p.clip*k)
   if(p.strategy==='VWAP')t=Math.floor(p.qty*p.weights.slice(0,k).reduce((a,v)=>a+v,0)/p.weights.reduce((a,v)=>a+v,0))
   return `H${x(k)}V${y(t)}`
  }).join(' '):''
  return `<div class="row"><h2>Cumulative shares</h2><small class="al-legend"><span>Target</span> <span>Filled</span></small></div>
   <svg class="al-curve" role="img" aria-label="${p.filled} of ${p.qty} shares filled over ${p.index} intervals" viewBox="0 0 508 181">
   ${grid}<text x="34" y="173">Start</text><text x="486" y="173" text-anchor="end">${p.slots} intervals</text>
   <path d="${done}" stroke="#62e5c7" stroke-width="4" fill="none"/>
   <path d="${plan+future}" stroke="#f0c477" stroke-width="2" stroke-dasharray="5 4" fill="none"/>
   ${p.timeline.map(r=>`<circle cx="${x(r.slot)}" cy="${y(r.cumulative)}" r="3.8" fill="#62e5c7" stroke="#111b29"/>`).join('')}</svg>`
 }
 function breakdown(p){
  const row=(title,value)=>`<div class="row"><small>${title}</small><b>${value}</b></div>`
  const labels={brokerage:'Brokerage',exchange:'Exchange',sebi:'SEBI',gst:'GST',stamp:'Stamp duty',stt:'STT'}
  return `<div class="al-costs"><h2>Transaction costs</h2>
   ${row('Decision midpoint',half(p.mid2))}${row('Timing',half(p.timing2))}${row('Trading',half(p.trading2))}
   <details><summary>Estimated fees <b>${cash(p.fees)}</b></summary>
   ${Object.entries(labels).map(([k,v])=>row(v,cash(p.components[k]||0))).join('')}</details>
   ${row('Unfilled shares',half(p.opportunity2))}
   ${row('Total shortfall',`<span class="${color(p.shortfall2)}">${half(p.shortfall2)}</span>`)}</div>`
 }
 function detail(p){
  const steps=p.timeline.map(r=>[r.slot||'Now',comparing()?r.elapsed+' s':time(r.at),r.order_id?'#'+r.order_id:'—',
   n(r.target),n(r.qty),n(r.filled),n(r.cumulative),cash(r.vwap),cash(r.fees)])
  return `<div class="al-metrics">
   ${stat('Filled',n(p.filled)+' / '+n(p.qty),n(p.fill_pct)+'% complete')}
   ${stat('Fill VWAP',cash(p.vwap),bp(p.slippage_bps)+' slippage')}
   ${stat('Shortfall',half(p.shortfall2),active(p)?'Pending close':bp(p.shortfall_bps))}
   </div>
   <div class="al-details"><div>${curve(p)}</div>${breakdown(p)}</div>
   <div class="al-steps"><div class="row"><h2>Child timeline</h2><small>${p.strategy==='VWAP'?esc(p.profile):p.strategy==='POV'?'Observed volume · '+n(p.timeline.at(-1)?.volume||0):'Whole shares'}</small></div>
   ${table(['Slot',comparing()?'Elapsed':'IST',comparing()?'Leg':'Order','Target','Sent','Fill','Total','VWAP','Fees'],steps,'Waiting for the first interval.')}
   <small>Positive costs are adverse. Fees use the current Trades & charges settings and do not change the ledger.</small></div>`
 }
 function parents(){
  const list=doc.parents
  const p=list.find(r=>r.id===selected)||list[0]
  if(!p)return `<div class="al-empty"><h2>No schedules for ${esc(symbol)}</h2>
   <p>Choose a quantity and a limit to start a paper order. The first child is due after one interval.</p>
   ${ops.nav(40,'Compare strategies first →')}</div>`
  selected=p.id
  const state=p.paused?'PAUSED':p.status
  const controls=live()&&accessDesk.can('trade')&&active(p)?`<div class="actions">
   ${p.paused?button('resume','Resume'):button('pause','Pause')}${button('cancel','Cancel remainder','al-cancel')}</div>`:''
  return `<div class="row"><div class="actions"><select id="al-parent" aria-label="Parent order">
    ${list.map(o=>ops.opt(o.id,'#'+o.id+' · '+o.strategy+' · '+o.side+' '+o.qty,o.id===p.id)).join('')}</select>
    ${ops.badge(state,state==='FILLED'?'ok':'')}</div>${controls}</div>
    <p>${esc(p.symbol)} · Limit ${cash(p.price)} · ${p.index} of ${p.slots} intervals · ${p.interval}s each
    ${p.due?' · Next '+time(p.due)+' IST':''}${p.reason?' · '+esc(p.reason):''}</p>${detail(p)}`
 }
 function results(){
  if(!comparison)return '<p>Run a comparison to see costs and fills.</p>'
  const rows=comparison.results,chosen=rows.find(p=>p.strategy===choice)||rows[0]
  const max=Math.max(1,...rows.map(p=>Math.abs(p.shortfall_bps||0)))
  return `<div class="row"><h2>Strategy comparison</h2>${button('export','Export CSV')}</div>
    <p>${esc(chosen.symbol)} · ${chosen.side} ${chosen.qty} · Limit ${cash(chosen.price)} · ${chosen.slots} × ${chosen.interval}s · ${esc(comparison.path)}
    · Start ${half(comparison.decision2)} · End ${cash(comparison.mark)}</p>
    <div class="al-compare">${table(['Method','Filled','VWAP','Slippage','Fees','Shortfall','Cost in bp'],rows.map(p=>[
     button('choose-'+p.strategy,p.strategy==='IMMEDIATE'?'Immediate':p.strategy,p===chosen?'active':''),
     n(p.fill_pct)+'%',cash(p.vwap),bp(p.slippage_bps),cash(p.fees),half(p.shortfall2),
     `<div class="al-bar ${color(p.shortfall_bps)}"><span style="width:${100*Math.abs(p.shortfall_bps||0)/max}%"></span>${bp(p.shortfall_bps)}</div>`
    ]))}</div>
    <p>Each method gets the same refreshed queues. ${esc(comparison.profile)} for VWAP · ${n(comparison.volume)} external shares · fees v${comparison.settings_version}.</p>
    <div class="row"><h2>${esc(chosen.strategy)} breakdown</h2><small>Simulation only</small></div>${detail(chosen)}`
 }
 function draw(){
  const pane=$('al-report')
  const expanded=pane.querySelector('details')?.open
  const scroll=pane.querySelector('.al-steps .scroll')?.scrollLeft
  pane.innerHTML=comparing()?results():parents()
  if(expanded&&pane.querySelector('details'))pane.querySelector('details').open=true
  if(scroll&&pane.querySelector('.al-steps .scroll'))pane.querySelector('.al-steps .scroll').scrollLeft=scroll
  $('al-budget').textContent=comparing()?'No ledger postings':
    cash(doc.available)+' available · '+doc.shares+' shares free · fees v'+doc.settings_version
 }
 function mount(){
  const nav=$('nav')
  if(nav.scrollHeight>nav.clientHeight)nav.scrollTop=nav.scrollHeight
  if(nav.scrollWidth>nav.clientWidth)nav.scrollLeft=nav.scrollWidth
  if(!draft)draft={symbol,side:'BUY',strategy:'TWAP',qty:8,slots:4,interval:5,price:price('BUY'),participation:20,clip:2,path:'FLAT'}
  root().innerHTML=`<div class="row xr-top"><div class="actions">
    <select id="al-symbol" aria-label="Instrument" ${!live()?'disabled':''}>${doc.symbols.map(s=>ops.opt(s,s,s===symbol)).join('')}</select>
    <i>${live()?'PAPER ONLY':'OFFLINE SAMPLE'}</i><small id="al-budget"></small></div>
    <div class="actions">${ops.nav(36,'Market depth')}${ops.nav(38,'Execution quality')}${ops.nav(41,'Smart routing')}
     ${comparing()?ops.nav(39,'Algo execution'):ops.nav(40,'Compare strategies')}${live()?button('reload','Refresh'):''}</div></div>
   <div role="alert" id="al-error"></div>
   <div class="al-layout"><section><div class="row"><h2>${comparing()?'Scenario':'Parent order'}</h2><small>${cash(doc.anchor)}</small></div>
    ${ticket()}<p>${comparing()?'Fictional market paths. Each interval resets depth and moves the mark by zero or five paise. Account limits apply only to paper orders.':
    'Cash or shares stay reserved while paused. A cancelled child returns its unfilled quantity to the parent.'}</p></section>
    <section id="al-report"></section></div>`
  inputs()
  draw()
 }
 function poll(g){
  clearTimeout(timer)
  if(!valid(g)||!live()||comparing()||waiting)return
  timer=setTimeout(async()=>{
   try{
    const next=await ops.request(api+'?symbol='+encodeURIComponent(symbol)+'&since='+doc.revision+'&settings='+doc.settings_version)
    if(!valid(g)||waiting)return
    if(!next.unchanged){
     doc=next;draw();inputs()
    }
    $('al-error').textContent=''
   }catch(e){if(valid(g))$('al-error').textContent=e.message;return}
   poll(g)
  },doc.parents.some(p=>active(p)&&!p.paused)?1800:9000)
 }
 async function send(op){
  if(waiting||!live())return
  const g=++gen
  clearTimeout(timer)
  const body=inputs()
  const id=selected
  waiting=true
  $('al-error').textContent=''
  root().querySelectorAll('button:not([data-tab]),select,input').forEach(b=>b.disabled=true)
  try{
   if(op==='compare'){
    const data=await ops.request(api+'/benchmark',{...body,strategy:'TWAP',path:draft.path},doc.csrf)
    if(!valid(g))return
    comparison=data;choice=draft.strategy
   }else{
    const result=op==='start'?await ops.request(api,body,doc.csrf):
     await ops.request(api+'/control',{op,parent_id:id},doc.csrf)
    if(!valid(g))return
    selected=result.receipt.order_id
    const data=await ops.request(api+'?symbol='+encodeURIComponent(symbol))
    if(!valid(g))return
    doc=data
   }
   draw()
  }catch(e){
   if(valid(g))$('al-error').innerHTML=notice(esc(e.message)+' · Check the parent list before retrying.')
  }finally{
   if(valid(g)){
    waiting=false
    root().querySelectorAll('button,select,input').forEach(b=>b.disabled=false)
    inputs()
    if(!$('al-error').textContent)poll(g)
   }
  }
 }
 function click(e){
  const b=e.target.closest('button')
  if(!b)return
  if(b.dataset.tab==='36')depthDesk.select(symbol)
  if(b.dataset.tab==='38')executionDesk.select(symbol)
  if(b.dataset.tab==='41')routingDesk.select(symbol)
  const action=b.dataset.algo
  if(!action||b.disabled)return
  e.stopPropagation()
  if(action==='reload')return start()
  if(action.startsWith('choose-')){choice=action.slice(7);draw();return}
  if(action==='export'){
   const keys=['strategy','symbol','side','qty','filled','fill_pct','vwap','slippage_bps','fees','timing2','trading2','opportunity2','shortfall2','shortfall_bps']
   const header=keys.map(k=>k.endsWith('2')?k.slice(0,-1)+'_paise':['fees','vwap'].includes(k)?k+'_paise':k)
   const csv=comparison.results.map(p=>keys.map(k=>p[k]==null?'':k.endsWith('2')?p[k]/2:p[k]).join(','))
   return ops.save('benchmark-'+symbol+'.csv',[header.join(','),...csv].join('\r\n'),'text/csv')
  }
  if(['pause','resume','cancel'].includes(action))send(action)
 }
 async function start(){
  stop()
  const g=gen
  waiting=false
  if(!live()&&!D.exchangeExample?.algorithms){root().innerHTML=ops.launch();return}
  root().onclick=click
  root().onsubmit=e=>{e.preventDefault();send(comparing()?'compare':'start')}
  root().oninput=e=>{
   if(e.target.form?.id!=='al-ticket')return
   if(e.target.name==='side')e.target.form.elements.limit.value=(price(e.target.value)/100).toFixed(2)
   inputs()
  }
  root().onchange=e=>{
   if(e.target.id==='al-symbol'){select(e.target.value);start()}
   if(e.target.id==='al-parent'){selected=Number(e.target.value);draw()}
  }
  root().innerHTML='<section role="status">Loading execution data…</section>'
  try{
   const data=live()?await ops.request(api+'?symbol='+encodeURIComponent(symbol)):D.exchangeExample.algorithms
   if(!valid(g))return
   symbol=data.symbol;doc=data;comparison=live()?null:data.benchmark
   mount()
   if(comparing()&&live())await send('compare')
   else poll(g)
  }catch(e){
   if(valid(g))root().innerHTML=box('Execution unavailable',notice(esc(e.message))+ops.nav(tab,'Retry'))
  }
 }
 return {start,stop,view,select}
})()
