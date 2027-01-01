'use strict'
const marginDesk=(()=>{
 const {view,live,request,nav,save,badge,cash,pnl}=ops
 const url='/api/v1/paper/margin'
 const tabs=['Positions','Collateral','Stress lab','Activity','Policy','Portfolio risk','Liquidation']
 const percent=v=>v==null?'—':(v/100).toLocaleString('en-IN',{maximumFractionDigits:2})+'%'
 const amount=v=>(v/100).toFixed(2)
 const at=t=>new Date(t*1000).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit'})
 const status=v=>badge(v.replaceAll('_',' '),['HEALTHY','RECOVERED'].includes(v)?'ok':v==='WARNING'?'due':'bad')
 const button=(k,label,primary=false)=>`<button type="button" data-mg="${k}" class="${primary?'ops-primary':''}">${label}</button>`
 const field=(label,name,value,max=999999,step=1,min=step)=>`<label>${label}<input name="${name}" type="number" required min="${min}" max="${max}" step="${step}" value="${value}"></label>`
 const options=(name,choices)=>`<select name="${name}" aria-label="${name}">${choices.map(([value,label])=>`<option value="${esc(value)}">${esc(label)}</option>`).join('')}</select>`
 const form=(k,content,label,primary=false)=>`<form data-mgform="${k}">${content}<button type="submit" class="${primary?'ops-primary':''}">${label}</button></form>`
 const tile=(label,value,hint)=>`<div class="mg-tile"><div class="cap">${label}</div><strong>${value}</strong><small>${hint}</small></div>`
 const meter=(v,color)=>`<div class="mg-track"><span style="width:${Math.max(0,Math.min(100,v))}%;background:${color}"></span></div>`
 function overview(r){
  const usage=r.usage??10000,color=r.call?'var(--r)':usage>=r.policy.warning?'var(--amber)':'var(--a)'
  const arc='M18 92 A74 74 0 0 1 166 92'
  return `<div class="mg-grid">
   <section class="mg-gauge"><div><div class="row"><h2>Margin usage</h2>${status(r.status)}</div>
    <svg viewBox="0 0 184 108" role="img" aria-label="Margin usage ${percent(r.usage)}">
     <path d="${arc}" pathLength="100" stroke="#263c51"/><path d="${arc}" pathLength="100" stroke="${color}" stroke-dasharray="${Math.min(100,usage/100)} 100"/>
     <text x="92" y="74" text-anchor="middle" fill="${color}">${percent(r.usage)}</text>
     <text class="mg-small" x="92" y="94" text-anchor="middle">of margin equity</text>
    </svg></div><div class="mg-values">
    ${[['Initial required',cash(r.initial)],['Maintenance',cash(r.maintenance)],['Order reserves',cash(r.reserved)],['Available',pnl(r.available)]].map(([k,v])=>`<div class="row"><span>${k}</span><strong>${v}</strong></div>`).join('')}
    </div></section>
   <div class="mg-stats">${tile('MARGIN EQUITY',cash(r.equity),cash(r.capital)+' capital + P&L + credit')}
   ${tile('GROSS EXPOSURE',cash(r.exposure),cash(r.market)+' in filled positions')}
   ${tile('ELIGIBLE COLLATERAL',cash(r.eligible),'After haircuts and asset caps')}
   ${tile('DAY P&L',pnl(r.day_pnl),'Unrealized '+cash(r.unrealized)+' · Realized '+cash(r.realized))}</div>
   </div>`
 }
 function notices(r,editable){
  return `${r.call?`<section class="mg-call" role="alert"><div class="row"><h2>Margin call #${r.call.id}</h2>${status(r.status)}</div>
    <p>Maintenance shortfall <strong>${cash(r.shortfall)}</strong> · Restore initial coverage with <strong>${cash(r.restore)}</strong> · Deadline ${at(r.call.deadline)} IST</p>
    New orders, fills and collateral releases are blocked. Add paper cash, pledge assets, reduce positions or cancel open orders.
    ${editable?`<div class="actions">${button('tab-1','Manage collateral')+button('tab-0','Review positions')+button('tab-6','Liquidation plan')}</div>`:''}</section>`:''}
    ${r.stale.length?`<section class="ops-review">Stale marks · ${r.stale.map(esc).join(', ')}. Last values remain visible. Confirm current paper prices before increasing risk.</section>`:''}`
 }
 function positions(r,edit){
  const symbols=r.positions.map(p=>[p.symbol,p.symbol])
  const held=r.positions.filter(p=>p.qty)
  const risk=table(['Instrument','Mark','Held','Working','Exposure','Initial','Unrealized'],r.positions.map(p=>[
    esc(p.symbol),cash(p.price),p.qty,p.working,cash(p.exposure),cash(p.initial),pnl(p.unrealized)]))
  return `<section><div class="row"><h2>Exposure by instrument</h2><small>${r.source?'FIX snapshot · '+esc(r.source.epoch.slice(0,8))+' · r'+r.source.revision:'Independent paper positions'}</small></div>${risk}
    <div class="row mg-foot"><small>Indicative buying power at base rate · ${cash(r.buying_power)}. Add-ons can reduce the approved amount.</small>
    ${edit&&!held.length&&!r.source&&!r.orders.length&&!r.realized?button('import','Copy FIX positions'):''}</div></section>
   ${edit?`<section><h2>Paper orders</h2>
    ${!r.orders.length&&!held.length?'<p>Try reserving 350 INFY, fill the order, then mark INFY at ₹80 to open a simulated margin call.</p>':''}
    ${!r.call?form('reserve','<label>Buy instrument'+options('symbol',symbols)+'</label>'+field('Shares','qty',350),'Review reservation',true):''}
    ${r.orders.map(o=>`<div class="mg-order"><strong>#${o.id} · ${esc(o.symbol)} · ${o.remaining} open</strong>${r.call?'':form('fill',`<input type="hidden" name="order" value="${o.id}">`+field('Fill shares','qty',o.remaining,o.remaining),'Review fill',true)}${button('cancel-'+o.id,'Cancel order')}</div>`).join('')}
    ${held.length?form('close','<label>Reduce position'+options('symbol',held.map(p=>[p.symbol,p.symbol+' · '+p.qty+' held']))+'</label>'+field('Shares','qty',1),'Review sale'):''}
   </section>`:''}`
 }
 function collateral(r,edit){
  return `<section><div class="row"><h2>Collateral inventory</h2><small>Credit limit ${cash(r.cap)} per asset</small></div>
   <p>Fictional inventory held separately from trading positions. Pledged assets contribute credit after the haircut.</p>
   <div class="mg-assets">${r.collateral.map(a=>`<div>
    <div class="row"><strong>${esc(a.symbol)}</strong>${badge(percent(a.haircut)+' haircut','due')}</div>
    <div class="row"><small>${a.pledged} pledged · ${a.free} free</small><span>${cash(a.mark)} per unit</span></div>
    ${meter(100*a.pledged/a.units,'var(--a)')}
    ${[['Pledged value',a.gross],['Haircut',-a.deduction],['Above cap',-a.capped],['Eligible credit',a.eligible]].map(([k,v])=>`<div class="row"><span>${k}</span><strong>${cash(v)}</strong></div>`).join('')}
    ${edit?form('collateral',`<input type="hidden" name="symbol" value="${a.symbol}"><label>Action${options('type',[['pledge','Pledge'],['release','Release']])}</label>`+field('Units','qty',Math.min(50,a.free||a.pledged),a.units),'Review units',true)
      +form('haircut',`<input type="hidden" name="symbol" value="${a.symbol}">`+field('Haircut %','bp',amount(a.haircut),100,.01,0),'Review haircut'):''}
    </div>`).join('')}</div></section>`
 }
 function scenario(s){
  return `<div class="mg-stats">${tile('STRESSED EQUITY',cash(s.equity),'Change '+cash(s.change))}
   ${tile('INITIAL REQUIRED',cash(s.initial),'Maintenance '+cash(s.maintenance))}
   ${tile('FREE MARGIN',pnl(s.available),'After the common price shock')}
   ${tile('SHORTFALL',cash(s.shortfall),s.shortfall?'Below maintenance':'Maintenance covered')}</div>`
 }
 function lab(r,edit){
  const s=r.scenario
  return `<section><div class="row"><h2>Correlated stress test</h2>${badge('Preview only')}</div>
   <p>Apply the same price shock to all securities and collateral. Increase margin rates and haircuts by percentage points. The book stays unchanged.</p>
   <div class="mg-sliders">${[['shock','Price change',-90,90,'%'],['volatility','Volatility add-on',0,50,' pp'],['haircut','Extra haircut',0,75,' pp']].map(([name,label,min,max,unit])=>
    `<label><span class="row">${label}<strong><output>${s[name]/100}</output>${unit}</strong></span><input type="range" name="${name}" min="${min}" max="${max}" value="${s[name]/100}" ${edit?'':'disabled'}></label>`).join('')}</div>
   <div id="mg-scenario" aria-live="polite">${scenario(s)}</div></section>`
 }
 function activity(r,edit){
  const rows=r.history.slice().reverse(),values=rows.map(e=>Math.min(150,(e.usage??15000)/100))
  return `<section><div class="row"><h2>Margin history</h2>${badge('Replay verified','ok')}</div>
   ${rows.length?`<div class="mg-bars" aria-label="Usage by event, oldest first">${values.map((v,i)=>`<span title="r${rows[i].revision} · ${percent(rows[i].usage)}" style="height:${Math.max(3,v/1.5)}%;background:${v>=100?'var(--r)':v>=80?'var(--amber)':'var(--a)'}"></span>`).join('')}</div><small>Usage per event · oldest first · chart capped at 150%</small>`:''}
   ${table(['Revision','Time · IST','Event','State','Equity','Initial','Free','Credit change'],r.history.map(h=>[
    h.revision,at(h.at),esc(h.message),status(h.status),cash(h.equity),cash(h.initial),pnl(h.available),pnl(h.collateral_change)]),'No activity yet.')}
   ${edit&&r.revision?form('replay',field('Replay saved revision','as_of',r.history[0]?.revision||1,r.revision),'View snapshot'):''}
   ${edit?`<div class="actions">${r.next_before?button('older','Older entries'):''}${r.history[0]?.revision!==r.revision&&r.revision?button('latest','Latest'):''}</div>`:''}</section>`
 }
 function policy(r,edit){
  const p=r.policy
  const entries=[['initial','Initial %'],['maintenance','Maintenance %'],['warning','Warning %'],['concentration','Concentration add-on %'],['liquidity','TCS liquidity add-on %']]
  const fields=entries.map(([k,name])=>field(name,k,amount(p[k]),100,.01,0)).join('')+
    field('Concentration threshold ₹','threshold',amount(p.threshold),10000000,.01)+field('Call window · minutes','grace',p.grace,1440)
  return `<section><h2>Fictional risk policy</h2><p>Initial margin applies to filled and open buys. Maintenance includes the full reserve on open orders. The concentration add-on applies only to value above the threshold per symbol. Existing call deadlines stay fixed.</p>
   ${edit?form('policy',fields,'Review policy',true):`<fieldset disabled>${fields}</fieldset>`}</section>`
 }

 function portfolio(r,edit){
  const p=r.portfolio,c=r.controls,active=c.portfolio
  const legend=[...r.positions.map(o=>o.symbol)]
  const share=(v,t)=>t?100*v/t:0
  const limits=field('Correlation %','correlation',amount(c.correlation),100,.01,0)
    +field('Per asset · % of ₹15,000','cap_bp',amount(c.cap_bp),100,.01,1)
  const method='<label>Margin model'+options('portfolio',active?[['1','Portfolio'],['0','Classic']]:[['0','Classic'],['1','Portfolio']])+'</label>'
  const items=[['Initial required',p.classic,p.initial],['Maintenance',p.classic_maintenance,p.maintenance],
   ['Collateral credit',p.classic_credit,p.credit],['Free margin',r.cash_equity+p.classic_credit-p.classic,r.cash_equity+p.credit-p.initial]]
  return `<div class="mg-risk-layout">
   <section class="mg-compare"><div class="row"><h2>Margin comparison</h2>${badge(active?'Portfolio active':'Classic active','ok')}</div>
    <p>Switching to portfolio margin changes free margin by <strong>${pnl(p.free_change)}</strong> versus classic.</p>
    ${table(['Requirement','Classic','Portfolio'],items.map(([name,a,b])=>[name,cash(a),cash(b)]))}
    <div class="mg-legend"><small>Largest holding · ${percent(p.largest_bp)}</small><small>Correlation · ${percent(c.correlation)}</small></div>
   </section>
   <section class="mg-shocks"><div class="row"><h2>Loss by scenario</h2>${badge('Simulated','due')}</div>
    <p>${p.gross?'Worst scenario · '+esc(p.worst)+' · '+cash(p.worst_loss):'Fill a paper position to compare losses.'}</p>
    ${p.scenarios.map(s=>`<div class="mg-shock"><div class="row"><span>${esc(s.name)}</span><strong>${cash(s.loss)}</strong></div>
     <div class="mg-stack" role="img" aria-label="${legend.map(k=>esc(k)+' '+cash(s.losses[k])).join(' · ')}">${legend.map((k,i)=>`<i class="mg-c${i}" style="width:${share(s.losses[k],p.worst_loss)}%" title="${esc(k)} · ${cash(s.losses[k])}"></i>`).join('')}</div></div>`).join('')}
    <div class="mg-legend">${legend.map((k,i)=>`<small><i class="mg-c${i}"></i>${esc(k)}</small>`).join('')}</div>
   </section></div>
   <section><div class="row"><h2>Portfolio requirement</h2><strong>${cash(p.initial)}</strong></div>
    <div class="mg-components">${[['Diversified base',p.normal],['Scenario add-on',p.scenario_addon],['Concentration',p.concentration],['Liquidity',p.liquidity],['Buy orders',p.reserves]].map(([name,v])=>`<div><small>${name}</small><strong>${cash(v)}</strong></div>`).join('')}</div>
    <small>Filled exposure ${cash(p.gross)} · Risk equivalent ${cash(p.equivalent)} · After 80% floor ${cash(p.effective)} · Diversification saves ${cash(p.diversification)} before scenarios.</small>
   </section>
   <section><h2>Portfolio settings</h2><p>Only filled positions diversify. The worst loss sets a floor on the base charge. Each asset can supply up to ${cash(p.cap)} of credit under portfolio margin. This cuts credit by ${cash(p.credit_reduction)} at current pledges.</p>
    ${edit?form('portfolio',method+limits,'Review margin model',true):`<small>Per asset limit · ${percent(c.cap_bp)} of the classic cap</small>`}</section>`
 }
 function liquidation(r,edit){
  const a=r.recovery,c=r.controls,t=a.totals,plan=a.plan
  const explanation={
   OFF:'Automatic liquidation is off. A call can be resolved manually by the account owner.',
   ARMED:'Monitoring for a margin call. Automatic reductions begin only after the grace period.',
   MANUAL:'Preview only. To run this plan, enable automatic liquidation below.',
   STALE:'Automatic recovery is paused. Confirm current marks before resuming.',
   GRACE:'The call can still be covered with a deposit, collateral or a smaller position.',
   WAITING:'Balances will be checked again before the next reduction.',
   DUE:'The next worker scan will recheck this account and take one step.',
   FUNDING_REQUIRED:'There are no open orders or positions left. Add virtual funds or collateral.',
   DEFAULTED:'All exposure is gone. A deficit remains. Add virtual funds or eligible collateral to recover.'
  }
  const action=plan?.kind==='cancel'?'Cancel order #'+plan.order+' · '+esc(plan.symbol):
   plan?`Close ${plan.qty} ${esc(plan.symbol)} at ${cash(plan.price)}`:'No reduction planned'
  const next=plan?.kind==='sell'?`<div class="mg-components">
    <div><small>Estimated cost</small><strong>${cash(plan.cost)}</strong></div>
    <div><small>Margin released, net</small><strong>${pnl(plan.relief)}</strong></div>
    <div><small>Free after sale</small><strong>${pnl(plan.available)}</strong></div></div>`:''
  const choices=c.automatic?[['1','Automatic after deadline'],['0','Manual only']]:[['0','Manual only'],['1','Automatic after deadline']]
  const fields='<label>Recovery mode'+options('automatic',choices)+'</label>'+field('Shares per step','clip',c.clip,1000)
   +field('Base cost · bp','cost_bp',c.cost_bp,50,1,0)
  const events=r.history.filter(h=>h.liquidation||h.transition||['controls','deadline','fund','pledge'].includes(h.action))
  return `<div class="mg-risk-layout">
   <section class="mg-next"><div class="row"><h2>Next paper action</h2>${badge(a.phase.replaceAll('_',' '),['STALE','DEFAULTED','FUNDING_REQUIRED'].includes(a.phase)?'bad':c.automatic?'ok':'due')}</div>
    <strong class="mg-decision">${action}</strong>
    <p>${explanation[a.phase]}</p>${next}
    <small>${a.due?'Eligible from '+at(a.due)+' IST · ':''}The worker checks every ${a.interval} seconds.</small>
    ${edit&&c.automatic?`<div class="actions">${button('pause','Review switch to manual')}</div>`:''}
   </section>
   <section><div class="row"><h2>Recovery totals</h2><small>Since reset</small></div>
    <div class="mg-values">${[['Orders cancelled',t.cancelled],['Simulated sales',t.sales],['Shares closed',t.shares],['Execution cost',cash(t.cost)],['Still needed',cash(r.restore)]].map(([label,v])=>`<div class="row"><span>${label}</span><strong>${v}</strong></div>`).join('')}</div>
   </section></div>
   <section><h2>Liquidation settings</h2><p>Cancel open buys first, then reduce one holding at a time. Each step uses fresh balances. Cost per share uses the base rate for INFY, twice that for RELIANCE and three times for TCS. 100 bp = 1%.</p>
    ${edit?form('liquidation',fields,'Review recovery settings',true):`<small>${c.automatic?'Automatic':'Manual'} · up to ${c.clip} shares · ${c.cost_bp} bp base cost</small>`}</section>
   <section><div class="row"><h2>Recovery timeline</h2>${button('tab-3','View activity')}</div>
   ${table(['Revision','Time · IST','Event','Cost','Free margin','State'],events.map(h=>[
    h.revision,at(h.at),esc(h.message),h.liquidation?cash(h.liquidation.cost||0):'—',pnl(h.available),status(h.status)]),'No recovery events on this page.')}</section>`
 }
 function toolsPanel(r){
  const marks=[...r.positions.map(p=>[p.symbol,p.price]),...r.collateral.map(a=>[a.symbol,a.mark])]
  const choices=marks.map(([s,p])=>[s,s+' · '+cash(p)])
  return `<section class="mg-tools"><div class="row"><h2>Simulation controls</h2><small>${at(r.now)} IST · Fictional marks expire after 15 minutes</small></div>
   <div class="mg-controls">${form('mark','<label>Instrument'+options('symbol',choices)+'</label>'+field('New mark ₹','price',80,1000000,.01),'Review mark')}
    ${form('fund',field('Virtual cash ₹','amount',5000,10000000,.01),'Review deposit')}
    ${form('advance',field('Minutes','minutes',r.policy.grace,1440),'Advance clock')}</div>
    <div class="actions">${button('refresh','Confirm all marks')+button('reset','Reset simulation')}</div></section>`
 }
 const approval=body=>typeof accessDesk!=='undefined'&&accessDesk.team()&&['pledge','release','haircut'].includes(body.action)
 function review(r,p){
  const v=p.result,b=p.body
  const detail=({controls:b.controls?
    (b.controls.portfolio?'Portfolio margin · '+percent(b.controls.correlation)+' correlation · '+percent(b.controls.cap_bp)+' asset cap. ':'Classic margin. ')+
    (b.controls.automatic?'Automatic liquidation can cancel simulated orders and close up to '+b.controls.clip+' shares per step after the call deadline. Base cost '+b.controls.cost_bp+' bp.':'Only manual recovery will be available.'):'',
   reset:'This clears only the simulation. Earlier events stay in Activity.',
   import:'Copies filled quantities, costs and marks once. Your virtual capital is unchanged.',
   mark:esc(b.symbol)+' at '+cash(b.price),fund:'Virtual deposit of '+cash(b.amount),
   haircut:esc(b.symbol)+' · '+percent(b.bp), policy:'New policy · '+percent(v.policy.initial)+' initial and '+percent(v.policy.maintenance)+' maintenance.'})[b.action]||''
  return `<section class="ops-review" tabindex="-1" id="mg-review"><div class="row"><h2>${esc(v.receipt.message)}</h2>${status(v.status)}</div>
   <p>${detail} ${approval(b)?'A different administrator or risk officer must approve this request before it changes your inventory.':'No change is saved until confirmation.'}</p>
   ${table(['Impact','Current','Proposed'],[['Margin equity','equity'],['Initial margin','initial'],['Free margin','available'],['Collateral credit','eligible'],['Shortfall','shortfall']].map(([label,k])=>[label,cash(r[k]),cash(v[k])]))}
   <div class="actions">${button('apply',approval(b)?'Request approval':'Confirm simulation',true)+button('dismiss','Back')}</div></section>`
 }
 function markup(r,tab,online,pending,message){
  const edit=online&&!pending&&!r.historical
  return `<div class="row"><div class="actions">${badge(r.historical?'Historical replay':online?'Paper only':'Recorded example','due')}<small>Revision ${r.revision} · ${r.calls} margin call${r.calls===1?'':'s'}</small><small id="mg-live"></small></div>
    <div class="actions">${nav(49,'FIX gateway')+nav(50,'Clearing')+nav(52,'Trade lifecycle')+button('export','Export report')+(online?button('reload',r.historical?'Return to current':'Refresh'):'')}</div></div>
    <p class="mg-intro">${r.historical?'Read-only snapshot at '+at(r.now)+' IST. The current paper account can continue processing.':online?'Independent margin account · No broker connection. Capital, positions and collateral are simulated.':esc(r.caption||'Read-only example · A fall in INFY from ₹100 to ₹80 triggers a call. Pledging 50 fictional GILT units restores coverage.')}</p>
    ${r.historical?`<div class="mg-replay row"><strong>Saved revision ${r.revision} of ${r.head_revision} at load</strong><div class="actions">${r.revision>1?button('rev-'+(r.revision-1),'Previous'):''}${r.revision<r.head_revision?button('rev-'+(r.revision+1),'Next'):''}${button('reload','Exit replay',true)}</div></div>`:''}
    ${!online?`<div class="mg-mode">${button('demo-call','Pledge example')+button('demo-risk','Diversified portfolio')+button('demo-sale','Automatic recovery')}</div>`:''}
    <div role="alert"></div>${message?`<div role="status" class="ops-success">${esc(message)}</div>`:''}
    ${pending?review(r,pending):''}${notices(r,edit)}${overview(r)}
    <div class="mg-nav">${[0,5,6,1,2,3,4].map(i=>`<button data-mg="tab-${i}" type="button" aria-pressed="${tab===i}" ${pending?'disabled':''}>${tabs[i]}${(i===5&&r.controls.portfolio)||(i===6&&r.controls.automatic)?' · On':''}</button>`).join('')}</div>
    ${[positions,collateral,lab,activity,policy,portfolio,liquidation][tab](r,edit)}
    ${edit?toolsPanel(r):''}`
 }
 function instruction(f,r){
  const a=f.dataset.mgform,values=new FormData(f),n=k=>Number(values.get(k)),paise=k=>Math.round(n(k)*100),symbol=values.get('symbol')
  switch(a){
   case 'portfolio':return {action:'controls',controls:{...r.controls,portfolio:n('portfolio')===1,correlation:paise('correlation'),cap_bp:paise('cap_bp')}}
   case 'liquidation':return {action:'controls',controls:{...r.controls,automatic:n('automatic')===1,clip:n('clip'),cost_bp:n('cost_bp')}}
   case 'reserve':case 'close':return {action:a,symbol,qty:n('qty')}
   case 'collateral':return {action:values.get('type'),symbol,qty:n('qty')}
   case 'fill':return {action:a,order:n('order'),qty:n('qty')}
   case 'haircut':return {action:a,symbol,bp:paise('bp')}
   case 'fund':return {action:a,amount:paise('amount')}
   case 'mark':return {action:a,symbol,price:paise('price')}
   case 'advance':return {action:a,minutes:n('minutes')}
   case 'policy':return {action:a,policy:Object.fromEntries([...values.keys()].map(k=>[k,k==='grace'?n(k):paise(k)]))}
  }
 }
 async function start(){
  const root=$('ops-51'),online=live()
  root.classList.add('mg')
  let r,pending,message='',tab=0,busy=false,dirty=false,socket,timer,seq=0
  const query=s=>root.querySelector(s)
  function paint(){
   seq++;dirty=false
   root.innerHTML=markup(r,tab,online,pending,message)
   root.querySelectorAll('.scroll table').forEach(grid=>{
    const labels=Array.from(grid.querySelectorAll('th'),n=>n.textContent)
    grid.querySelectorAll('tbody tr').forEach(tr=>Array.from(tr.cells).forEach((td,i)=>td.dataset.label=labels[i]))
   })
   if(pending)query('#mg-review').focus()
   if(online)feedStatus(socket?.readyState===1?'Connected':'Polling')
  }
  function error(e){
   const target=query('[role=alert]')||root
   target.innerHTML=`<div class="ops-error">${esc(e.message)} ${button('reload','Refresh')}</div>`
   target.scrollIntoView({block:'nearest'})
  }
  function feedStatus(label){
   if(query('#mg-live'))query('#mg-live').textContent=r?.historical?'Read only':label
  }
  async function execute(kind,extra={}){
   if(!online||busy)return
   busy=true
   root.setAttribute('data-mutating','')
   try{
    message=''
    if(kind==='preview'){
     if(extra.action==='import'){
      const fix=await request('/api/v1/paper/fix')
      extra={action:'import',epoch:fix.drop_copy.epoch,fix_revision:fix.recovery.revision}
     }
     const body={expected:r.revision,...extra}
     const result=await request(url+'/preview',body,r.csrf)
     pending={body,result}
    }else if(kind==='apply'){
     if(approval(pending.body)){
      await accessDesk.propose('margin',pending.body,pending.body.expected)
      return
     }
     r=await request(url,pending.body,r.csrf)
     message=(r.replayed?'Already recorded · ':'')+r.receipt.message
     if(r.receipt.transition)message+=' · '+r.status.replaceAll('_',' ')
     if(pending.body.action==='reset')tab=0
     pending=null
    }else{
     const filter=kind==='older'?'?before='+r.next_before:kind==='replay'?'?as_of='+extra.revision:''
     r=await request(url+filter)
     if(kind==='replay')tab=5
     pending=null
    }
    loaded=Date.now()
    paint()
    if(kind==='apply')query('[role=status]').scrollIntoView({block:'nearest'})
   }catch(e){error(e)}
   finally{busy=false;root.removeAttribute('data-mutating')}
  }
  root.addEventListener('submit',e=>{
   e.preventDefault()
   if(busy||pending||!online||r?.historical||!e.target.dataset.mgform)return
   if(e.target.dataset.mgform==='replay')return execute('replay',{revision:Number(new FormData(e.target).get('as_of'))})
   execute('preview',instruction(e.target,r))
  })
  root.addEventListener('click',e=>{
   const k=e.target.closest('button')?.dataset.mg
   if(!k||busy)return
   if(k==='export'){
    const {csrf,...data}=r
    return save('paper-margin.json',JSON.stringify(data,null,2),'application/json')
   }
   if(k.startsWith('tab-')&&!pending){tab=Number(k.slice(4));message='';return paint()}
   if(!online){
    if(k.startsWith('demo-')&&D.marginExample.examples){
     const type=k.slice(5)
     r=type==='call'?D.marginExample:D.marginExample.examples[type]
     tab=type==='call'?1:type==='risk'?5:6
     paint()
    }
    return
   }
   if(k.startsWith('rev-')&&r.historical)return execute('replay',{revision:Number(k.slice(4))})
   if(r?.historical&&k!=='reload')return
   if(k==='pause'&&!pending)return execute('preview',{action:'controls',controls:{...r.controls,automatic:false}})
   if(['reload','latest','older'].includes(k))return execute(k)
   if(k==='dismiss'){pending=null;return paint()}
   if(k==='apply'&&pending)return execute('apply')
   if(pending)return
   if(k.startsWith('cancel-'))return execute('preview',{action:'cancel',order:Number(k.slice(7))})
   if(['refresh','reset','import'].includes(k))execute('preview',{action:k})
  })
  root.addEventListener('input',e=>{
   dirty=true
   if(!online||e.target.type!=='range')return
   const n=++seq
   e.target.parentElement.querySelector('output').textContent=e.target.value
   clearTimeout(timer)
   timer=setTimeout(async()=>{
    if(!root.isConnected||seq!==n)return
    const params=new URLSearchParams()
    for(const field of root.querySelectorAll('input[type=range]'))params.set(field.name,Math.round(Number(field.value)*100))
    try{
     const res=await request(url+'?'+params)
     if(seq!==n)return
     if(res.revision!==r.revision)throw Error('Balances changed. Refresh before comparing scenarios.')
     r.scenario=res.scenario
     query('#mg-scenario').innerHTML=scenario(res.scenario)
    }catch(e){if(seq===n)error(e)}
   },180)
  })
  function shutdown(){
   clearTimeout(timer)
   if(socket){socket.onclose=socket.onmessage=null;socket.close();socket=null}
   window.removeEventListener('pagehide',shutdown)
  }
  function connect(){
   if(!root.isConnected||!window.WebSocket)return
   const endpoint=new URL(accessDesk.prefix+'/ws/v1/margin',location.href)
   endpoint.protocol=endpoint.protocol==='https:'?'wss:':'ws:'
   socket=new WebSocket(endpoint)
   socket.onopen=()=>feedStatus('Connected')
   socket.onmessage=e=>{
    const data=JSON.parse(e.data)
    if(data.revision!==r?.revision&&root.isConnected&&!busy&&!r?.historical){
     if(dirty||pending)feedStatus('Changed · refresh to review')
     else execute('reload')
    }
   }
   socket.onclose=()=>{if(root.isConnected){feedStatus('Polling');setTimeout(connect,5000)}}
  }
  function sync(){
   if(!root.isConnected){shutdown();return}
   const expired=r&&r.stale.length===0&&Object.entries(r.stamps).some(([key,stamp])=>
     (r.positions.some(p=>p.symbol===key&&p.exposure)||r.collateral.some(a=>a.symbol===key&&a.pledged))&&
     stamp+r.stale_after<=r.now+(Date.now()-loaded)/1000)
   if(!busy&&!pending&&!dirty&&r&&!r.historical&&!document.hidden&&(expired||socket?.readyState!==1)){
    loaded=Date.now();execute('reload')
   }
   setTimeout(sync,5000)
  }
  let loaded=Date.now()
  if(!online){
   if(!D.marginExample){root.innerHTML=ops.launch();return}
   r=D.marginExample;paint();return
  }
  await execute('reload')
  window.addEventListener('pagehide',shutdown)
  connect()
  setTimeout(sync,5000)
 }
 return {view,start,markup,overview,instruction}
})()
