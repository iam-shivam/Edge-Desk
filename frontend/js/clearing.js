'use strict'
const clearingDesk=(()=>{
 const {view,live,request,badge,cash,nav,save}=ops
 const url='/api/v1/paper/fix/clearing'
 const money=v=>v?cash(Math.abs(v))+(v>0?' in':' out'):'₹0.00'
 const shares=legs=>Object.entries(legs).filter(([k,v])=>k!=='INR'&&v).map(([k,v])=>
  `<span class="cl-share">${v>0?'+':'−'}${Math.abs(v).toLocaleString('en-IN')} ${esc(k)}</span>`).join(' ')||'—'
 const leg=legs=>`<strong>${money(legs.INR)}</strong> · ${shares(legs)}`
 const count=(n,one,many=one+'s')=>n+' '+(n===1?one:many)
 const state=s=>badge(s,s==='FAILED'?'bad':['SETTLED','NETTED'].includes(s)?'ok':'due')
 const open=r=>r.batches.find(b=>Object.keys(b.remaining).length)
 const focus=r=>open(r)||r.pending[0]||r.batches.at(-1)
 const action=(key,label,primary=false)=>`<button type="button" data-cl="${key}" class="${primary?'ops-primary':''}">${label}</button>`
 const metric=(name,value,hint)=>`<div class="cl-metric"><div class="cap">${name}</div><div class="big">${value}</div><small>${hint}</small></div>`
 function metrics(r){
  const net=r.outstanding.INR||0
  return `<div class="cl-metrics">
    ${metric(net>0?'CASH RECEIVABLE':net<0?'CASH PAYABLE':'NET CASH DUE',cash(Math.abs(net)),'Across open dates · INR')}
    ${metric('SHARES DUE',shares(r.outstanding),'Receive (+) / deliver (−)')}
    ${metric('SETTLED CASH',cash(r.balances.INR||0),'After completed transfers')}
    ${metric('EXECUTIONS',r.active,count(r.cursor,'event')+' · '+count(r.batches.length,'batch','batches'))} </div>`
 }
 function netting(r){
  const b=focus(r)
  if(!b)return `<section class="cl-empty"><h2>Start with a simulated fill</h2><p>Log on in FIX gateway and send the default INFY paper buy. The first 40 shares will appear here automatically.</p>${nav(49,'Open FIX gateway →')}</section>`
  const net=Math.abs(b.total.INR||0),pct=b.gross?Math.round(100*net/b.gross):0
  const title=b.id?'Batch '+b.id:'Open obligations'
  return `<section class="cl-net"><div class="row"><h2>${title}</h2>${state(b.status||'Unbatched')}</div>
    <small>Due ${esc(b.due)} · ${count(b.executions.length,'execution event')}</small>
    <div class="cl-compare"><div class="row"><span>Gross cash movements</span><strong>${cash(b.gross)}</strong></div>
     <div class="cl-track"><span style="width:${b.gross?100:0}%"></span></div>
     <div class="row"><span>Net cash</span><strong>${money(b.total.INR)}</strong></div>
     <div class="cl-track cl-netted"><span style="width:${pct}%"></span></div>
     <small>${cash(b.gross-net)} offset by netting</small></div>
    ${table(['Member','Cash','Shares'],Object.entries(b.members).map(([member,legs])=>[esc(member),money(legs.INR),shares(legs)]))}
    <small>Dealer A and Dealer B are fictional counterparties. All members sum to zero.</small></section>`
 }
 function controls(r,online,pending){
  const b=open(r),next=r.pending[0],last=r.ledger.at(-1)
  let body=''
  if(pending)body='<p>Review the proposed changes above. The amounts on this page stay unchanged until confirmation.</p>'
  else if(r.blocked)body='<p role="alert">Execution differences found. Check the FIX gateway before proceeding.</p>'
  else if(!b&&!next)body=`<p>${r.cursor?'All obligations are closed.':'No obligations yet.'} New fills and adjustments enter the next open cycle.</p>`
  else if(b){
   body=`<div class="cl-due"><small>Remaining in batch ${b.id}</small><div>${leg(b.remaining)}</div></div>
    ${last?.batch===b.id&&last.reason?`<p class="ops-error">${esc(last.reason)}. Neither leg moved. Retry when ready.</p>`:''}
    ${online?`<form id="cl-payment"><label>Simulated delivery date<input type="date" name="day" required min="${r.cutoff}" value="${r.processing_day}"></label>
      <label>% of remaining balance · rounded down to whole baskets<input name="percent" type="number" min="1" max="100" step="1" value="100" required></label>
      <button type="submit" class="ops-primary">${b.status==='FAILED'?'Review retry':'Review delivery'}</button>
      <details><summary>Simulate a failure</summary><label>Reason<select name="reason"><option>Settlement outage</option><option>Cash unavailable</option><option>Securities unavailable</option></select></label>
      ${action('fail','Review failed delivery')}</details></form>`:
      '<p>This example shows the first half of a net delivery. The remaining cash and shares are still due.</p>'}`
  }else {
   body=`<div class="cl-due"><small>Earliest date · ${esc(next.due)}</small><div>${leg(next.total)}</div></div>
    <p>Lock the net amounts for this date. Later adjustments enter a new cycle. Delivery is a separate step.</p>
    ${online?action('lock','Review batch',true):''}`
  }
  return `<section class="cl-control"><div class="row"><h2>Delivery versus payment</h2>${badge('Paper')}</div>${body}
    <p class="cl-hint">Cash and securities move together. Dates may advance beyond today in this simulation.</p></section>`
 }
 function review(p){
  const x=p.result.receipt,cmd=p.body
  let description
  if(cmd.action==='calendar')description=`Replace the holiday list with ${x.holidays.map(esc).join(', ')||'weekends only'}. Open dates become ${x.pending.map(esc).join(', ')||'none'}.`
  else if(cmd.action==='lock')description=`Lock ${x.count} events due ${x.due} in batch ${x.batch}. Net obligation · ${leg(x.total)}. No cash or shares move at lock.`
  else description=`Batch ${x.batch} on ${x.day} · ${state(x.status)}<p>${x.reason?esc(x.reason)+'. No transfer.':'Transfer · '+leg(x.desk)}</p>Remaining · ${leg(x.remaining)}`
  return `<section class="ops-review" id="cl-review" tabindex="-1"><h2>Review paper changes</h2>
    <div>${description}</div><div class="actions">${action('confirm',cmd.action==='calendar'?'Save calendar':cmd.action==='lock'?'Confirm lock':x.reason?'Record failure':'Confirm delivery',true)}${action('cancel','Cancel')}</div></section>`
 }
 function records(r,online){
  const queue=r.pending.map(p=>['Open',esc(p.due),p.executions.length,money(p.total.INR),shares(p.total),state('Pending')])
  const batches=r.batches.slice().reverse().map(b=>['#'+b.id,esc(b.due),b.executions.length,money(b.remaining.INR),shares(b.remaining),state(b.status)])
  const type={F:'Fill',G:'Correction',H:'Reversal'}
  return `<section><div class="row"><h2>Settlement queue</h2><small>T+1 · IST working days</small></div>
    ${table(['Batch','Due','Events','Cash left','Shares left','Status'],[...queue,...batches],'No settlement dates yet.')}
    <details><summary>Settlement calendar · ${r.holidays.length} extra closures</summary>
     <p>Weekends are excluded. List additional closures as YYYY-MM-DD separated by commas. Locked dates stay fixed.</p>
     ${online&&!r.blocked&&r.epoch?`<form id="cl-calendar"><label>Non-settlement dates<input name="dates" maxlength="1600" value="${esc(r.holidays.join(', '))}" placeholder="2027-01-26, 2027-08-16"></label><button type="submit">Review calendar</button></form>`:esc(r.holidays.join(', ')||'Weekends only')}</details></section>
   <section><div class="row"><h2>Delivery ledger</h2><small>Desk and clearing house · opposite entries</small></div>
    ${table(['Batch','Day','Result','Desk','Clearing house','Reason'],r.ledger.slice().reverse().map(e=>['#'+e.batch,esc(e.day),state(e.status),leg(e.desk),leg(e.house),esc(e.reason||'—')]),'No deliveries recorded.')}
    <div class="cl-check"><span>Effective trades · ${leg(r.audit.effective)}</span><span>Delivered · ${leg(r.settled)}</span><span>Open · ${leg(r.outstanding)}</span></div></section>
   <section><details><summary>FIX execution history · ${count(r.cursor,'event')}</summary>
    ${table(['Execution','Type','Ref','Date','Trade','Cash change','Share change','Batch'],r.executions.slice().reverse().map(e=>[esc(e.execution),type[e.event],esc(e.ref||'—'),esc(e.day),
      (e.side==='1'?'Buy ':'Sell ')+e.qty+' '+esc(e.symbol)+' @ '+cash(e.price),money(e.delta.INR),shares(e.delta),e.batch?'#'+e.batch:'Open']),'No FIX executions.')}</details></section>`
 }
 function markup(r,online,pending,message){
  const sessions=r.archives.length?`<select id="cl-book" aria-label="FIX session"><option value="">Current FIX session</option>${r.archives.map(a=>
   `<option value="${esc(a.epoch)}" ${r.epoch===a.epoch?'selected':''}>Archived · ${esc(a.epoch.slice(0,8))} · ${a.cursor} events</option>`).join('')}</select>`:''
  return `<div class="row cl-head">
    <div class="actions">${badge(online?r.archived?'Archived session':'Paper FIX':'Recorded example','due')}
    ${badge(r.blocked?'Review FIX':'Reconciled',r.blocked?'bad':'ok')}<small>${r.epoch?esc(r.epoch.slice(0,8))+' · ':''}Revision ${r.revision}</small></div>
    <div class="actions">${sessions}${nav(49,'FIX gateway')+nav(51,'Margin Centre')+nav(52,'Trade lifecycle')}${online?action('refresh','Refresh'):''}${action('export','Export report')}</div></div>
   <p class="cl-caption">${online?'Each FIX session clears separately. Deliveries leave the main paper portfolio unchanged.':'Read-only example · Buy 100 INFY at ₹100, then sell 40 at ₹101. Half the net obligation has been delivered.'}</p>
   <div role="status" aria-live="polite">${message?`<div class="ops-success">${esc(message)}</div>`:''}</div><div role="alert"></div>
   ${pending?review(pending):''}${metrics(r)}
   <div class="cl-grid">${netting(r)}${controls(r,online,pending)}</div>${records(r,online&&!pending)}`
 }
 async function start(){
  const root=$('ops-50'),online=live()
  root.classList.add('clearing')
  let r, pending, busy=false, dirty=false, message=''
  function paint(){
   root.innerHTML=markup(r,online,pending,message)
   root.querySelectorAll('.scroll table').forEach(grid=>{
    const labels=Array.from(grid.querySelectorAll('th'),x=>x.textContent)
    grid.querySelectorAll('tbody tr').forEach(tr=>Array.from(tr.cells).forEach((td,i)=>td.dataset.label=labels[i]))
   })
   if(pending)root.querySelector('#cl-review').focus()
  }
  function error(e){
   const target=root.querySelector('[role=alert]')||root
   const status=root.querySelector('[role=status]')
   if(status&&target!==root)status.textContent=''
   target.innerHTML=`<div class="ops-error">${esc(e.message)} ${action('refresh','Refresh')}</div>`
   target.scrollIntoView({block:'nearest'})
  }
  async function execute(kind,data){
   if(!online||busy)return
   busy=true
   root.setAttribute('data-mutating','')
   try{
    message=''
    if(kind==='preview'){
     const body={epoch:r.epoch,archived:r.archived,expected:r.revision,...data}
     const result=await request(url+'/preview',body,r.csrf)
     pending={body,result}
    }else if(kind==='confirm'){
     r=await request(url,pending.body,r.csrf)
     message=r.replayed?'Already recorded. No duplicate posting.':r.receipt.status==='FAILED'?'Failure recorded. No balances moved.':
      ({lock:'Batch locked.',deliver:'Paper delivery recorded.',calendar:'Calendar updated.'})[pending.body.action]
     pending=null
    }else{
     const epoch=kind==='select'?data:r?.archived?r.epoch:''
     r=await request(url+(epoch?'?epoch='+encodeURIComponent(epoch):''))
     pending=null
    }
    dirty=false
    paint()
    if(kind==='confirm')root.querySelector('[role=status]').scrollIntoView({block:'nearest'})
   }catch(e){error(e)}
   finally{busy=false;root.removeAttribute('data-mutating')}
  }
  function delivery(f,fail){
   if(!f.reportValidity())return
   const e=f.elements
   execute('preview',{batch:open(r).id,day:e.day.value,...(fail?{action:'fail',reason:e.reason.value}:
    {action:'deliver',percent:Number(e.percent.value)})})
  }
  root.addEventListener('input',()=>{dirty=true})
  root.addEventListener('change',e=>{
   if(e.target.id==='cl-book')execute('select',e.target.value)
  })
  root.addEventListener('submit',e=>{
   e.preventDefault()
   if(busy||pending||!online)return
   if(e.target.id==='cl-payment')delivery(e.target,false)
   if(e.target.id==='cl-calendar'){
    const holidays=e.target.elements.dates.value.split(',').map(x=>x.trim()).filter(Boolean)
    execute('preview',{action:'calendar',holidays})
   }
  })
  root.addEventListener('click',e=>{
   const name=e.target.closest('button')?.dataset.cl
   if(busy||!name)return
   if(name==='export'){
    const {csrf,archives,...report}=r
    return save('paper-clearing.json',JSON.stringify(report,null,2),'application/json')
   }
   if(!online)return
   if(name==='refresh')return execute('refresh')
   if(name==='cancel'){pending=null;return paint()}
   if(name==='confirm'&&pending)return execute('confirm')
   if(pending)return
   if(name==='lock')execute('preview',{action:'lock',due:r.pending[0].due})
   if(name==='fail')delivery(root.querySelector('#cl-payment'),true)
  })
  async function watch(){
   if(!root.isConnected)return
   if(r&&!r.archived&&!pending&&!busy&&!dirty&&!document.hidden&&!root.querySelector('details[open]')){
    const before=r
    try{
     const next=await request(url)
     if(root.isConnected&&before===r&&!pending&&!dirty&&!busy&&
       (next.revision!==r.revision||next.epoch!==r.epoch||next.blocked!==r.blocked||next.today!==r.today)){
      r=next;message='Updated from the paper clearing journal.';paint()
     }
    }catch(e){if(before===r&&!pending&&!busy){dirty=true;error(e)}}
   }
   if(root.isConnected)setTimeout(watch,8000)
  }
  if(!online){
   if(!D.clearingExample){root.innerHTML=ops.launch();return}
   r=D.clearingExample;paint();return
  }
  await execute('refresh')
  if(root.isConnected)setTimeout(watch,8000)
 }
 return {view,start,markup,open,shares}
})()
