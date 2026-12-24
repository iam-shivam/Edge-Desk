'use strict'
const settlementDesk=(()=>{
 const {live,view,cash,pnl,badge,nav,input,opt,actions,preview,launch,request,save,warn}=ops
 const api='/api/v1/posttrade'
 const button=(label,key,value='',disabled=false)=>`<button type="button" data-pt="${key}" data-value="${esc(value)}" ${disabled?'disabled':''}>${label}</button>`
 const submit=(label,disabled=false)=>`<button type="submit" class="ops-primary" ${disabled?'disabled':''}>${label}</button>`
 const auditFlag=r=>badge(r.audit.ok?'Ledger balanced':'Review ledger',r.audit.ok?'ok':'bad')
 const statementFlag=r=>badge(r.statement_status||'UNCHECKED',r.statement_status==='MATCHED'?'ok':r.statement_status==='MISMATCH'?'bad':'')
 let selectedDate=''
 function header(r){
  const checked=r.as_of
  const labels=actions(badge('Paper · '+r.source)+auditFlag(r)+'<small>Account r'+r.revision+' · Book v'+r.version+'</small>')
  return `<div class="row ops-top">${labels}
    ${live()?`<form data-form="date" class="actions"><label>As of <input type="date" name="as_of" value="${checked}" min="${r.min_as_of}" required></label>${submit('Preview')}${button('Refresh','refresh')}</form>`:esc(checked)+' · IST'}</div>
    ${!r.audit.ok?notice(r.audit.errors.map(esc).join('<br>')):''}
    ${r.as_of>r.today?notice('Projected date. Saving an entry advances the simulation to '+checked+'. You cannot backdate later entries.') : ''}`
 }
 function timeline(r){
  const s=r.summary, count=s.settled+s.pending+s.due
  const earliest=r.fills.filter(f=>f.status==='PENDING').map(f=>f.due_date).sort()[0]
  return `<section><div class="row"><h2>Delivery status</h2><small>${count} fills · T+1 simulation</small></div>
   <div class="pt-stages">${[['Pending',s.pending],['Due',s.due],['Settled',s.settled]].map(([k,v])=>`<div><div class="row"><small>${k}</small><strong>${v}</strong></div>
    <div class="pt-track"><span style="width:${100*v/(count||1)}%"></span></div></div>`).join('')}</div>
   ${!count?'<p>Fill a simulated order in Paper Desk to create the first obligation. Backtest and replay fills stay separate.</p>':
    `<p>${!r.working_day?'Non-settlement day. Preview a working date before processing.':s.due?'All due fills will be delivered together.':'No obligations due on this date.'} ${earliest?'Next due '+earliest+'.':''}</p>`}
   <div class="actions">${live()&&accessDesk.can('settle')?`<button class="ops-primary" type="button" data-pt="settle" ${s.due&&r.working_day&&r.audit.ok?'':'disabled'}>${accessDesk.team()?'Propose settlement':'Settle due fills'} (${s.due})</button>
   ${earliest?button('Preview '+earliest,'project',earliest):''}`:''}${nav(14,'Paper desk') + nav(22,'Financial audit →')}</div>
   </section>`
 }
 function bridge(r){
  const s=r.summary, net=s.settled_cash+s.receivable-s.payable, balance=s.cash+s.dividends+s.adjustments
  return box('Cash reconciliation',`<div class="ops-spec">
   <div>Settled cash<strong>${cash(s.settled_cash)}</strong></div>
   <div>Receivable · sales${pnl(s.receivable)}</div><div>Payable · purchases${pnl(-s.payable)}</div>
   <div>After open obligations<strong>${cash(net)}</strong></div>
   <div>Paper cash<strong>${cash(s.cash)}</strong></div>
   <div>Dividends / adjustments<strong>${pnl(s.dividends)} / ${pnl(s.adjustments)}</strong></div>
   <div>Difference<strong>${pnl(net-balance)}</strong></div></div>`)
 }
 function holdings(r){
  return box('Holdings and cost basis',table(['Stock','Paper qty','Base settled','Action shares','Delivered','Settled cost','Open P&L · paper'],
    r.positions.map(p=>[esc(p.symbol),n(p.qty),n(p.settled_qty),n(p.extra_qty),n(p.delivered_qty),cash(p.settled_cost),pnl(p.unrealized)]),'No paper fills yet.'))
 }
 function queue(r){
  return box('Settlement queue',table(['Fill','Stock','Side','Qty','Value','Trade date','Due date','Delivered','Status'],
   r.fills.map(f=>[esc(f.id),esc(f.symbol),esc(f.side),n(f.qty),cash(f.amount),f.trade_date,f.due_date,f.settled_on||'—',badge(f.status,f.status==='SETTLED'?'ok':f.status==='DUE'?'due':'')]),
   'Awaiting filled Paper Desk orders.'))
 }
 function calendar(r){
  const dates=r.holidays.join(', ')
  return box('Settlement calendar',`<p>One working day after the trade. Weekends are excluded. Enter additional exchange and bank holidays manually.</p>
    ${live()&&accessDesk.can('risk')?`<form data-form="calendar"><label>Non-settlement dates<textarea name="dates" maxlength="1500" placeholder="YYYY-MM-DD, YYYY-MM-DD">${esc(dates)}</textarea></label>
     ${submit('Review calendar')}</form><p><small>Replaces the saved list. Already settled batches retain their dates.</small></p>`:`<small>${esc(dates||'Weekends only')}</small>`}`)
 }
 function corporate(r){
  const available=r.positions.filter(p=>p.delivered_qty>0&&!r.fills.some(f=>f.symbol===p.symbol&&f.status!=='SETTLED'))
  return box('Manual corporate actions',`<p>Simulate an entitlement on delivered shares in this book only. For scheduled events and record-date eligibility, use Corporate actions.</p>
   ${actions(nav(34,'Corporate actions')+nav(35,'Portfolio NAV'))}
   ${live()&&accessDesk.can('risk')&&available.length?`<form data-form="action"><div class="ops-fields"><label>Stock<select name="symbol">${available.map(p=>opt(p.symbol,p.symbol+' · '+n(p.delivered_qty),false)).join('')}</select></label>
    <label>Type<select name="kind"><option value="DIVIDEND">Cash dividend</option><option value="SPLIT">Share split</option><option value="BONUS">Bonus shares</option></select></label></div>
    <div class="ops-fields" id="pt-ratio">${input('INR per delivered share','amount',1,.01,1000000,.01)}</div>
    ${submit('Review action',!r.working_day||!r.audit.ok)}</form>`:'<small>Requires a fully settled stock and a working date.</small>'}`)
 }
 function settlement(r){
  const s=r.summary
  return tiles([tile('Settled cash',cash(s.settled_cash),'After recorded deliveries'),tile('Payable',cash(s.payable),'Pending and due purchases'),
   tile('Receivable',cash(s.receivable),'Pending and due sales'),tile('Realized P&L',pnl(s.settled_realized),'Settled sales only')])+
   `<div class="cols">${timeline(r)}${bridge(r)}</div>${queue(r)}${holdings(r)}<div class="half">${calendar(r)}${corporate(r)}</div>`
 }
 function comparison(r){
  const st=r.statement
  const details=st?`<p>Checked ${st.checked} rows · ${st.differences.length} differences. Deltas are statement minus book.</p>
    ${st.ok?'':table(['Symbol','Issue','Share Δ','Amount Δ'],st.differences.map(x=>[esc(x.symbol),esc(x.reason),n(x.delta_qty),pnl(x.delta_paise)]))}`:''
  return `<section><div class="row"><h2>Statement comparison</h2>${statementFlag(r)}</div>${details}
   <p>Compare your settled balances in INR. Use one CASH row and total cost for each delivered holding.</p>
   <div class="actions">${button('Export book CSV','template')}${nav(32,'Reconciliation inbox')}${nav(33,'Trades & charges')}</div>
   ${live()&&accessDesk.team()?'<p><small>Use the inbox to track differences, assign an investigator and request independent review.</small></p>':''}
   ${live()&&accessDesk.can('audit')?`<form data-form="statement"><label>Load local CSV<input id="pt-file" type="file" accept=".csv,text/csv"></label>
    <textarea name="csv_text" aria-label="Statement CSV" maxlength="16384" required rows="4" placeholder="symbol,qty,amount_inr&#10;CASH,0,100000.00"></textarea>
    <small>Only a comparison record is saved. The CSV and individual differences are not archived.</small>
    <div class="actions">${submit('Compare and record',!r.audit.ok)}</div></form>`:`<pre>${esc(r.statement_template)}</pre>`}
    </section>`
 }
 function adjustments(r){
  return box('Cash adjustment',`<p>Post a signed, simulated correction with an explanation. An opposite entry reverses the amount while preserving the original record.</p>
   ${live()&&accessDesk.can('audit')?`<form data-form="adjust"><div class="ops-fields">${input('Signed INR · negative for a debit','amount','',-1000000,1000000,.01)}</div>
   <label>Reason<input type="text" name="reason" placeholder="Reason for the correction" minlength="5" maxlength="160" required></label>
   <div class="actions">${submit('Review adjustment',!r.audit.ok)}</div></form>`:''}`)
 }
 function archive(r){
  return `<section><div class="row"><h2>Audit history</h2>${actions((live()&&accessDesk.can('audit')?button('Record snapshot','audit'):'')+button('Export history','export'))}</div>
    <p>Each entry records the account revision and post-trade balances. Expand an entry to see the saved figures.</p>
    ${live()?'<small>End-of-day snapshot · '+(r.eod_enabled?'Enabled from 16:00 IST':'Manual · enable automatic audits in Daily close')+'</small>':''}
    ${r.events.length?r.events.map(e=>`<details class="wf-fold"><summary>#${e.version} · ${e.as_of} · ${esc(e.kind)} &nbsp; ${esc(e.message)}</summary>
     <p>Recorded ${dt(e.at)} IST · Account revision ${e.revision} · ${e.audit.ok?'Matched':'Review required'}</p>
      ${e.reason?`<p>Reason · ${esc(e.reason)}</p>`:''}
      ${table(['Settled cash','Due','Pending','Settled','Dividends','Adjustments','Settled P&L'],[[cash(e.snapshot.settled_cash),e.snapshot.due,e.snapshot.pending,e.snapshot.settled,cash(e.snapshot.dividends),pnl(e.snapshot.adjustments),pnl(e.snapshot.settled_realized)]])}
      ${e.batch?`<small>Fill IDs · ${e.batch.map(x=>esc(x.id)).join(', ')}</small>`:''}</details>`).join(''):'<small>No snapshots or settlement entries yet.</small>'}
    </section>`
 }
 function audit(r){
  const s=r.summary,a=r.audit
  return tiles([tile('Paper equity',cash(s.equity),'Marked to paper prices'),tile('Realized',pnl(s.realized),'Paper sales'),tile('Unrealized',pnl(s.unrealized),'Open paper positions'),tile('Journal postings',n(a.postings),n(a.decisions)+' decisions replayed')])+
   `<div class="half"><div>${bridge(r)}${adjustments(r)}</div>${comparison(r)}</div>${archive(r)}${holdings(r)}
    <div class="actions">${nav(21,'← Settlement')}${nav(31,'Daily close')}${nav(32,'Reconciliation inbox')}${nav(35,'Portfolio NAV')}</div>`
 }

 function start(){
  const el=$('ops-'+tab)
  let report, working=false, pending=null
  function draw(r){
   if(!el.isConnected)return
   report=r;selectedDate=r.as_of;pending=null
   el.innerHTML='<div role="alert"></div>'+preview()+header(r)+'<div id="pt-confirm" role="status"></div>'+
    (tab===21?settlement(r):audit(r))+'<p><small>Only paper fills enter this separate delivery book. Cash includes reservations. Corporate actions and cash adjustments cannot change Paper Desk buying power.</small></p>'
  }
  async function run(fn){
   if(working||!el.isConnected)return
   if(el.querySelector('[role=alert]'))el.querySelector('[role=alert]').innerHTML=''
   working=true;el.dataset.mutating='1'
   try{await fn()}catch(error){warn(el,error)}
   finally{working=false;delete el.dataset.mutating}
  }
  async function read(day){
   if(!live()){
    if(!D.settlementExample){el.innerHTML=launch();return}
    return draw(D.settlementExample)
   }
   draw(await request(api+(day?'?as_of='+encodeURIComponent(day):'')))
  }
  function review(key,body,text){
   pending={key,body}
   const approval=accessDesk.team()&&['settle','adjust','action','calendar'].includes(key)
   const c=$('pt-confirm')
   c.innerHTML=`<div class="ops-review"><strong>${esc(text)}</strong><p>${approval?'Request a second person to review this change. No balance changes until approval.':'This adds a permanent entry and fixes the earliest date for future entries.'} Book date · ${report.as_of}.</p>
    <div class="actions">${button(approval?'Send for approval':'Confirm entry','confirm')+button('Cancel','dismiss')}</div></div>`
   c.scrollIntoView({block:'center'})
   c.querySelector('button').focus({preventScroll:true})
  }
  async function record(){
   if(!pending||!live())return
   const {key,body}=pending
   const {version,revision,as_of,csrf}=report
   const payload={...body,revision,version,as_of}
   if(accessDesk.team()&&['settle','adjust','action','calendar'].includes(key)){
    await accessDesk.propose(key,payload)
    return
   }
   const r=await request(api+'/'+key,payload,csrf)
   if(!el.isConnected)return
   draw(r)
   $('pt-confirm').innerHTML=`<p class="ops-success">${r.replayed?'Previously saved · ':''}${esc(r.receipt.message)}</p>`
  }
  el.addEventListener('submit',e=>{
   e.preventDefault()
   if(!live()||working)return
   const f=new FormData(e.target), kind=f.get('kind'), symbol=f.get('symbol')
   const value=k=>+f.get(k), amount=Math.round(value('amount')*100)
   switch(e.target.dataset.form){
    case 'date': return run(()=>read(f.get('as_of')))
    case 'calendar':{
     const holidays=[...new Set(f.get('dates').split(/[,\s]+/).filter(Boolean))]
     return review('calendar',{holidays},holidays.length?'Replace calendar with '+holidays.join(', '):'Clear all custom holidays')
    }
    case 'statement':return review('statement',{csv_text:f.get('csv_text')},'Compare settled balances and record the result')
    case 'adjust':{
     const reason=f.get('reason').trim()
     if(!amount||reason.length<5)return warn(el,Error('Enter a nonzero amount and a reason of at least five characters.'))
     return review('adjust',{amount,reason},'Cash change '+cash(amount)+' · '+reason)
    }
    case 'action':{
     const held=report.positions.find(p=>p.symbol===symbol).delivered_qty
     const numerator=value('numerator'),denominator=value('denominator')
     const effect=kind==='DIVIDEND'?cash(held*amount)+' on '+held+' shares':numerator+':'+denominator+' on '+held+' shares'
     return review('action',{symbol,kind,...(kind==='DIVIDEND'?{amount}:{numerator,denominator})},symbol+' · '+kind+' · '+effect)
    }
   }
  })
  el.addEventListener('change',e=>{
   if(e.target.name==='kind'){
    const k=e.target.value
    $('pt-ratio').innerHTML=k==='DIVIDEND'?input('INR per delivered share','amount',1,.01,1000000,.01):
     input(k==='BONUS'?'Bonus shares':'New shares','numerator',k==='BONUS'?1:2,1,10000)+input('Per existing shares','denominator',1,1,10000)
   }
   if(e.target.id==='pt-file'&&e.target.files[0]){
    const file=e.target.files[0],field=e.target.form.elements.csv_text
    field.value=''
    run(async()=>{
     if(file.size>16384)throw Error('Use a UTF-8 CSV up to 16 KiB.')
     field.value=await file.text()
    })
   }
  })
  el.addEventListener('input',()=>{if(pending){pending=null;$('pt-confirm').innerHTML=''}})
  el.addEventListener('click',e=>{
   const b=e.target.closest('[data-pt]')
   if(!b||working)return
   e.stopPropagation()
   switch(b.dataset.pt){
    case 'refresh':return run(()=>read(''))
    case 'project':return run(()=>read(b.dataset.value))
    case 'settle':return review('settle',{},'Settle '+report.summary.due+' due fills')
    case 'audit':return review('audit',{},'Record this reconciliation snapshot')
    case 'confirm':return run(record)
    case 'dismiss':pending=null;$('pt-confirm').innerHTML='';break
    case 'template':return save('settled-'+report.as_of+'.csv',report.statement_template,'text/csv')
    case 'export':return save('audit-'+report.as_of+'.json',JSON.stringify({version:report.version,source:report.source,revision:report.revision,as_of:report.as_of,audit:report.audit,summary:report.summary,events:report.events},null,2),'application/json')
   }
  })
  run(()=>read(selectedDate))
 }
 return {start,view}
})()
