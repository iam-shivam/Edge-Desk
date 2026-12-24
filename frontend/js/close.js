'use strict'
// Daily processing and the audit trail for statement discrepancies.
const closeDesk=(()=>{
 const {live,view,cash,badge,nav,opt,actions,request,warn}=ops
 const daily=31,inbox=32
 let targetCase=null
 function openCase(id){
  targetCase=Number(id)
  try{ops.go(inbox)}finally{targetCase=null}
 }
 const detailTable=(heads,rows,empty)=>table(heads,rows.map(cols=>cols.map((value,i)=>
  `<span class="cl-cell-label" aria-hidden="true">${esc(heads[i])}</span><div class="cl-value">${value}</div>`)),empty)
 const states={open:'Open',investigating:'Investigating',pending_review:'Pending review',resolved:'Resolved'}
 const labels={...states,pending:'Pending',running:'Running',retry:'Retry scheduled',failed:'Failed',skipped:'Skipped',
  completed:'Completed',missed:'Missed',waiting:'Waiting',unavailable:'Unavailable',suspended:'Suspended',disabled:'Off'}
 const tint={open:'due',pending_review:'due',retry:'due',missed:'due',resolved:'ok',completed:'ok',failed:'bad',unavailable:'bad'}
 const flag=s=>badge(labels[s]||s,tint[s]||'')
 const button=(action,title,id='',cls='')=>`<button type="button" data-cl="${action}" data-id="${esc(id)}" class="${cls}">${title}</button>`
 const submit=title=>`<button type="submit" class="ops-primary">${title}</button>`
 const panel=(title,tag,content,cls='')=>`<section class="${cls}"><div class="row cl-heading"><h2>${title}</h2>${tag}</div>${content}</section>`
 const row=(label,value)=>`<div><span>${label}</span><strong>${value}</strong></div>`
 const metric=(name,value,subtitle)=>`<div class="cl-metric"><small>${name}</small><strong>${value}</strong><small>${subtitle}</small></div>`
 const stamp=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
 const time=value=>{
  if(!value)return '—'
  const d=new Date(value)
  return Number.isFinite(+d)?stamp.format(d).replace(',',''):'—'
 }
 const reason=(title='Reason',name='reason')=>`<label>${title}<input name="${name}" required minlength="5" maxlength="200" autocomplete="off" placeholder="5–200 characters for the audit trail"></label>`
 const limit=16384,tradeLimit=262144
 // The browser can keep the page alive when a user switches workspaces.
 window.addEventListener('pagehide',()=>{
  for(const field of document.querySelectorAll('#ops-32 [name="csv_text"], #ops-32 [type=file]'))field.value=''
  document.querySelector('#ops-32 #cl-confirm')?.remove()
 })
 const age=h=>h<1?'Under 1h':h<24?n(Math.floor(h))+'h':n(Math.floor(h/24))+'d '+n(Math.floor(h%24))+'h'
 const severity=item=>item.severity==='high'?badge('High','bad'):badge('Normal')
 const canManage=(data,active)=>active&&data.can_manage&&(!accessDesk.team()||accessDesk.can('risk'))
 function example(page){
  const at='2025-02-14T16:01:00+05:30'
  if(page===daily){
   const jobs=[['14','completed','Audit balanced.'],['13','missed','The service was offline at close.'],
    ['12','skipped','No fills or due obligations.'],['11','completed','Audit balanced.']]
    .map(([day,status,message],i)=>({date:'2025-02-'+day,status,message,updated:at.replace('14T',day+'T'),
     attempts:status==='missed'?0:1,audit_version:i===0?18:i===3?15:null,audit_ok:status==='completed'?true:null}))
   return {enabled:true,today:'2025-02-14',mode:'override',version:2,next_due:'2025-02-17T16:00:00+05:30',
    supervisor:{running:true,last_scan:at,interval_seconds:60},jobs,max_attempts:3,
    accounts:[{org:'home',account:'main',status:'completed',checked_at:at,date:'2025-02-14'},
      {org:'lotus',account:'training',status:'skipped',checked_at:at,date:'2025-02-14'}],
    history:[{action:'enabled',at:'2025-02-10T14:44:00+05:30',actor:'maya',reason:'Start weekday audit snapshots.'}]}
  }
  const items=[['open','CASH',32,null],['pending_review','INFY',5,'maya'],['resolved','CASH',2,'arjun']]
   .map(([state,symbol,hours,owner],i)=>{
    const stock=symbol!=='CASH',created=new Date(Date.parse(at)-hours*3600000).toISOString()
    const history=[{actor:'maya',action:'Import',state:'open',at:created,note:'Statement discrepancy recorded.'}]
    if(owner)history.push({actor:owner,action:'Investigation',state:'investigating',at:created,note:'Checked the settlement report.'},
     {actor:owner,action:'Submit',state:'pending_review',at,note:'The replacement statement matches the book.'})
    if(i===2)history.push({actor:'diya',action:'Approval',state,at,note:'Verified against the corrected statement.'})
    return {id:42-i,state,owner,age_hours:hours,escalated:i===0,severity:i===2?'normal':'high',maker:'maya',
     created,updated:i?at:created,resolved:i===2?at:null,history,version:history.length,actions:[],approval_id:null,
     differences:[{symbol,account_qty:stock?10:0,statement_qty:stock?9:0,delta_qty:stock?-1:0,
      account_paise:stock?1500000:8500000,statement_paise:stock?1350000:i===0?8450000:8490000,
      delta_paise:stock?-150000:i===0?-50000:-10000,reason:stock?'Quantity mismatch':'Amount mismatch'}]}
   })
  return {items,as_of:'2025-02-14',revision:23,version:18,can_import:false}
 }
 function top(page,active){
  const {org,account}=document.body.dataset
  const session=accessDesk.team()?badge('Team')+`<code>${esc(org||'home')} / ${esc(account||'main')}</code>`:badge('Personal')
  const links=page===daily?nav(inbox,'Reconciliation inbox'):nav(daily,'Daily close')+nav(33,'Trades & charges')
  const preview=page===daily?'Start <code>PaperDesk.cmd</code> to manage scheduled audits.':'Start <code>TeamDesk.cmd</code> and sign in to manage cases.'
  return `<div class="row ops-top">${actions((active?session:badge('Fictional example','due'))+'<small>IST · Paper only</small>')}
   ${actions(nav(22,'Financial audit')+links+(active?button('refresh','Refresh'):''))}</div>
   ${active?'':notice('Read-only fictional example. '+preview)}`
 }
 function dailyClose(d,active){
  const current=d.jobs.find(j=>j.date===d.today),sup=d.supervisor
  const manage=canManage(d,active),on=d.enabled
  const caption=current?.message||(on?'Awaiting the next eligible audit.':'Enable automatic audits for this account to begin.')
  const schedule=panel('Scheduled audit',badge(on?'Enabled':'Off',on?'ok':''),
   `<div class="cl-focus"><div class="row"><strong>${esc(d.today)}</strong>${flag(current?.status||(on?'waiting':'disabled'))}</div><p>${esc(caption)}</p></div>
    <div class="ops-spec">${row('Next scheduled cutoff',on?time(d.next_due):'Off')}
    ${row('Scheduler',!sup.running?'Stopped':sup.healthy===false?badge('Check service','bad'):'Running · '+n(sup.interval_seconds)+'s checks')}
    ${row('Last scan',time(sup.last_scan))}</div>`
   +(!sup.running&&on?notice('The scheduler is stopped. Check the server before relying on this schedule.'):
    sup.healthy===false?notice('The last scan encountered a problem. Check the server and verify outstanding audits.'):''))
  const controls=panel('Automation',badge(d.mode==='environment'?'Startup setting':'Account setting'),
   `<p>After 16:00 IST, check for fills or due obligations on working days. Audits record a snapshot. Settlement and adjustments still need a separate decision.</p>
   ${manage?`<form id="dc-policy" autocomplete="off">${reason()}${submit(on?'Disable automatic audits':'Enable automatic audits')}</form>`:
    '<small>Only authorized operators can change this setting.</small>'}`)
  const accounts=d.accounts||[]
  const summary=accounts.length?panel('Workspace status',badge(n(accounts.length)+' accounts'),
   detailTable(['Organization','Account','Audit date','Status','Checked · IST'],accounts.map(a=>[esc(a.org),esc(a.account),esc(a.date),flag(a.status),time(a.checked_at)]))
   +'<small>Open the relevant account to inspect its audit details.</small>'):''
  const jobs=panel('Audit history',badge('Up to '+n(d.max_attempts)+' attempts'),
   detailTable(['Business date','Status','Attempts','Book check','Updated · IST','Details'],d.jobs.map(j=>[
    esc(j.date),flag(j.status),n(j.attempts),j.audit_version==null?'—':badge(j.audit_ok?'Balanced':'Review',j.audit_ok?'ok':'bad')+' v'+n(j.audit_version),
    time(j.updated),`<div class="cl-comment">${esc(j.message||'—')}
     ${j.next_attempt?`<small>Next attempt · ${time(j.next_attempt)}</small>`:''}
     ${manage&&j.can_retry?button('retry','Retry audit',j.date):''}</div>`]),'No scheduled audits yet.')
   +'<small>Missed dates have no historical snapshot. Skipped dates had no eligible work.</small><div id="dc-retry-area"></div>')
  const activity=panel('Operator history','',detailTable(['Time · IST','Operator','Action','Audit date','Reason'],
   d.history.map(h=>[time(h.at),esc(h.actor),esc(h.action),esc(h.date),`<div class="cl-comment">${esc(h.reason)}</div>`]),'No manual changes.'))
  return `<div class="cl-pair">${schedule}${controls}</div>${jobs}${summary}${activity}`
 }
 function statement(){
  return `<div class="cl-csv">
   <label>Choose a UTF-8 CSV file<input type="file" name="file" accept=".csv,text/csv"></label>
   <label>Or paste a statement<textarea autocomplete="off" spellcheck="false" name="csv_text" maxlength="${limit}" rows="4" required
    placeholder="symbol,qty,amount_inr&#10;CASH,0,85000.00&#10;RELIANCE,10,15000.00"></textarea></label>
   <small>16 KiB maximum. Use <code>symbol,qty,amount_inr</code>, one CASH row and one row per delivered stock at total cost. Only discrepancy details and a fingerprint are retained.</small></div>`
 }
 function tradeFile(){
  return `<div class="cl-csv">
   <label>Choose a UTF-8 tradebook<input type="file" name="file" accept=".csv,text/csv"></label>
   <label>Or paste tradebook CSV<textarea autocomplete="off" spellcheck="false" name="csv_text" maxlength="${tradeLimit}" rows="4" required
    placeholder="trade_date,execution_id,order_id,symbol,side,qty,price_inr,charges_inr"></textarea></label>
   <small>One trading day · up to 2,000 rows and 256 KiB. Use the column order shown above.</small></div>`
 }
 function intake(d,active){
  if(!active||!d.can_import)return ''
  return `<section class="cl-import"><details id="rc-file-panel" ${d.items.length?'':'open'}>
   <summary>Compare a statement <span>Settled book · ${esc(d.as_of)} · v${n(d.version)}</span></summary>
   <form id="rc-import" autocomplete="off">${statement()}
    ${submit('Compare and open case')} <small>A matching statement opens no case.</small>
   </form></details></section>`
 }
 function discrepancy(item){
  const trade=item.trade_batch_id
  const lines=item.differences.map(x=>{
   const stock=x.symbol!=='CASH'
   const value=(qty,paise)=>cash(paise)+(stock?`<small>${n(qty)} shares</small>`:'')
   const ref=trade?`<small>Order ${esc(x.order_id)} · Fill ${esc(x.execution_id||'—')}</small>`:''
   return [`<strong>${esc(x.symbol)}</strong>${ref}<small>${esc(x.reason||x.issues?.join(', '))}</small>`,value(x.account_qty,x.account_paise),
    value(x.statement_qty,x.statement_paise),`<strong>${x.delta_paise>0?'+':''}${cash(x.delta_paise)}</strong>`+
     (stock?`<small>${x.delta_qty>0?'+':''}${n(x.delta_qty)} shares</small>`:'')]
  })
  const label=item.benefit_reference?'Benefit · '+esc(item.benefit_reference):trade?'Tradebook · '+esc(item.trade_date):'Original differences'
  const note=item.benefit_reference?'Reported credit minus expected benefit. '+nav(34,'Corporate actions'):
   trade?`Tradebook minus paper fills. Purchases add shares and reduce cash. ${button('batch','View batch #'+esc(trade),trade)}`:
   'Difference = statement minus settled book. Figures reflect the original import.'
  return `<div class="cl-diff"><h3>${label}</h3>${detailTable(['Instrument','Book',trade?'Tradebook':'Statement','Difference'],lines)}
   <small>${note}</small></div>`
 }
 function permitted(item,active){
  return active&&accessDesk.can('settle')?item.actions||[]:[]
 }
 function workflow(d,item,active){
  const available=permitted(item,active)
  const can=key=>available.includes(key)
  const form=(key,title,body,button)=>`<form id="rc-${key}" autocomplete="off" data-case="${esc(item.id)}" class="cl-action">
   <h3>${title}</h3>${body}${reason('Investigation note','note')}${submit(button)}</form>`
  const names=accessDesk.can('risk')?d.users:[accessDesk.user()?.username]
  const assign=can('assign')?form('assign',item.owner?'Reassign':'Start investigating',
   `<label>Investigator<select name="owner" required>${names.map(u=>opt(u,u,u===(item.owner||accessDesk.user()?.username))).join('')}</select></label>`,'Assign case'):''
  const note=can('note')?form('note','Investigation log','','Add note'):''
  const recheck=can('submit')?form('submit','Request independent review',item.benefit_reference?
   `<p>Reconcile the corrected credit in Corporate actions first, then confirm the reference here.</p>
   <label>Corporate action reference<input name="csv_text" maxlength="48" required></label>`:item.trade_batch_id?
   `<p>Attach the corrected tradebook for ${esc(item.trade_date)}. Include charges if previously reported. Use Trades &amp; charges to check the CSV format.</p>${tradeFile()}
   <label>Matching batch ID · only if rates were corrected<input name="replacement_batch_id" type="number" min="1" step="1" max="2147483647"></label>`:
   `<p>Attach a fresh statement matching the current settled book. Any adjustment must already be approved through the financial approval queue.</p>
   ${statement()}<label>Approved correction ID · optional<input name="approval_id" type="number" min="1" step="1" max="2147483647"></label>`,'Submit for review'):''
  const review=can('review')?form('review','Independent review',`<label>Decision<select name="decision">
   ${item.stale?'':opt('approve','Approve resolution',true)}${opt('return','Return to investigator',item.stale)}</select></label>`,'Review decision'):''
  const reopen=can('reopen')?form('reopen','Reopen investigation','','Reopen case'):''
  const prompt=item.state==='pending_review'?
   (item.stale?'The prior check is stale. A reviewer must return this case for a fresh comparison.':
    'A risk manager or administrator other than the importer and investigator must review the comparison.'):''
  return (prompt?notice(prompt):'')+assign+recheck+review+reopen+note
 }
 function evidence(event){
  const fields=[]
  if(event.owner)fields.push('Investigator · '+esc(event.owner))
  if(event.action==='submit'&&event.as_of)fields.push('Matched '+esc(event.as_of)+' · ledger r'+n(event.revision)+' · book v'+n(event.version))
  if(event.approval_id)fields.push('Correction #'+esc(event.approval_id))
  if(event.benefit_reference)fields.push('Benefit '+esc(event.benefit_reference)+' · v'+n(event.credit_version))
  if(event.settings_version!=null)fields.push('Fee schedule v'+n(event.settings_version))
  if(event.replacement_batch_id)fields.push(button('batch','Corrected batch #'+esc(event.replacement_batch_id),event.replacement_batch_id))
  if(event.decision)fields.push(event.decision==='approve'?'Resolution approved':'Returned for investigation')
  return fields.map(text=>`<small class="cl-evidence">${text}</small>`).join('')
 }
 function caseDetail(d,item,active){
  const stage=Object.keys(states).indexOf(item.state)
  const route=Object.values(states).map((name,i)=>`<li class="${i<=stage?'cl-done':''}" ${stage===i?'aria-current="step"':''}>${name}</li>`).join('')
  const fields=row('Opened by',esc(item.maker)+' · '+time(item.created))+row('Investigator',esc(item.owner||'Unassigned'))+
   row(item.resolved?'Time to resolution':'Age',age(item.age_hours))+
   (item.approval_id?row('Approved correction','#'+n(item.approval_id,0)+' '+nav(24,'Approvals')):'')
  const log=item.history.map(h=>`<li><div class="row"><strong>${esc(h.actor)} · ${esc(h.action)}</strong><small>${time(h.at)}</small></div>
   <p>${esc(h.note||'—')}</p>${evidence(h)}${flag(h.state)}</li>`).join('')
  const labels=actions(flag(item.state)+severity(item)+(item.escalated?badge('Escalated','bad'):''))
  return panel('Case #'+esc(item.id),labels,`<ol class="cl-stage" aria-label="Case progress">${route}</ol>
   <div class="ops-spec">${fields}</div>${discrepancy(item)}
   ${workflow(d,item,active)}<h3>Case history</h3><ol class="cl-log">${log}</ol>`)
 }
 function queue(d,filtered,selected,filters){
  const select=(name,label,choices)=>`<label>${label}<select name="${name}">${Object.entries(choices).map(([id,title])=>opt(id,title,id===filters[name])).join('')}</select></label>`
  const owners=[...new Set(d.items.map(x=>x.owner).filter(Boolean))]
  const fields=select('state','Stage',{'':'All stages',...states})+select('owner','Investigator',{'':'All investigators','-':'Unassigned',...Object.fromEntries(owners.map(u=>[u,u]))})+
   select('severity','Severity',{'':'Any severity',high:'High',normal:'Normal'})+select('age','Age',{'':'Any age',late:'Escalated',recent:'Under 24h',old:'24h or older'})
  const buttons=filtered.map(item=>{
   const symbols=[...new Set(item.differences.map(x=>x.symbol))]
   return `<button type="button" data-cl="case" data-id="${esc(item.id)}" aria-pressed="${item===selected}">
    ${item.trade_batch_id?`<small>Trades · Batch #${esc(item.trade_batch_id)} · ${esc(item.trade_date)}</small>`:''}
    <span class="row"><strong>#${esc(item.id)} · ${esc(symbols.slice(0,2).join(', '))}${symbols.length>2?' +'+(symbols.length-2):''}</strong>${flag(item.state)}</span>
    <span class="row"><small>${esc(item.owner||'Unassigned')} · ${age(item.age_hours)}</small>${item.escalated?badge('Escalated','bad'):severity(item)}</span>
    </button>`
  }).join('')
  return panel('Cases',badge(n(filtered.length)+' of '+n(d.items.length)),
   `<div id="rc-filter">${fields}</div><div class="cl-list">${buttons||'<p>No matching cases.</p>'}</div>`)
 }
 function casePage(d,selection,filters,active){
  const items=d.items
  const total=state=>items.filter(x=>x.state===state).length
  const metrics=metric('Unassigned',n(total('open')),'Awaiting investigation')+
   metric('Investigating',n(total('investigating')),'With an owner')+
   metric('Pending review',n(total('pending_review')),'Independent check')+
   metric('Escalated',n(items.filter(x=>x.escalated).length),'Open for 24h or more')
  const matches=items.filter(x=>(!filters.state||filters.state===x.state)&&(!filters.owner||filters.owner===(x.owner||'-'))&&
   (!filters.severity||filters.severity===x.severity)&&(!filters.age||(filters.age==='late'?x.escalated:filters.age==='old'?x.age_hours>=24:x.age_hours<24)))
  const selected=matches.find(x=>x.id===selection)||matches[0]
  const empty=items.length?'<p>Try different filters to see more cases.</p>':'<p>Discrepancies from statement imports will appear here. An investigator checks each difference against a fresh statement before independent review.</p>'
  const detail=selected?caseDetail(d,selected,active):panel(items.length?'No matching cases':'No cases yet','',empty)
  return `<div class="cl-metrics">${metrics}</div>${intake(d,active)}
   <div class="cl-grid">${queue(d,matches,selected,filters)}<div id="rc-detail" tabindex="-1">${detail}</div></div>`
 }
 // A statement must never enter ops.request's payload retry map.
 async function sendStatement(path,body,field,csrf,max=limit){
  const csv=field.value.trim()
  if(!csv||new TextEncoder().encode(field.value).byteLength>max)throw Error('Provide a UTF-8 CSV up to '+max/1024+' KiB.')
  const key=crypto.randomUUID()
  field.value=''
  let response,result
  try{
   response=await fetch(path,{method:'POST',cache:'no-store',credentials:'same-origin',redirect:'error',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':csrf,'Idempotency-Key':key},
    body:JSON.stringify({...body,csv_text:csv})})
   result=await response.json()
  }catch{throw Error('The response was lost. Refresh the inbox and check the case before trying again.')}
  if(!response.ok)throw Error(typeof result?.detail==='string'?result.detail:'Check the statement and refresh your inbox.')
  return result
 }
 async function fileChange(input,max=limit){
  const csv=input.form.elements.csv_text,file=input.files[0]
  input.value=''
  if(!file)return
  csv.value=''
  if(file.size>max)throw Error('The statement exceeds '+max/1024+' KiB.')
  try{csv.value=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())}
  catch{throw Error('Choose a UTF-8 CSV file.')}
  csv.focus()
 }
 function start(){
  const page=tab,el=$('ops-'+page),isDay=page===daily
  const api='/api/v1/'+(isDay?'daily-close':'cases')
  const active=live()&&(accessDesk.team()?accessDesk.can('book'):isDay)
  let data,selection=isDay?null:targetCase,confirmJob=null,filters={}
  el.classList.add('cl')
  function draw(message=''){
   if(!el.isConnected)return
   confirmJob=null
   const content=isDay?dailyClose(data,active):casePage(data,selection,filters,active)
   el.innerHTML=`<div role="alert"></div>${top(page,active)}
    ${message?`<div role="status" class="ops-success">${esc(message)}</div>`:''}${content}`
   if(message)el.querySelector('[role=status]')?.scrollIntoView({block:'nearest'})
  }
  async function run(task){
   if(!el.isConnected||el.dataset.mutating)return
   el.dataset.mutating='true'
   el.querySelector('[role=alert]')?.replaceChildren()
   try{await task()}catch(e){warn(el,e)}finally{delete el.dataset.mutating}
  }
  async function refresh(){
   data=active?await request(api):example(page)
   draw(selection&&!data.items.some(i=>i.id===selection)?'Requested case is outside the current list.':'')
  }
  function cancel(){
   confirmJob=null
   el.querySelector('#cl-confirm')?.remove()
  }
  function review(form,title,description,job){
   confirmJob=job
   form.insertAdjacentHTML('afterend',`<div id="cl-confirm" class="ops-review" role="status"><strong>${esc(title)}</strong>
    <p>${esc(description)}</p>${actions(button('confirm','Confirm','','ops-primary')+button('cancel','Cancel'))}</div>`)
   const area=el.querySelector('#cl-confirm')
   area.scrollIntoView({block:'nearest'})
   area.querySelector('button').focus({preventScroll:true})
  }
  function retry(date){
   if(!canManage(data,active)||!data.jobs.some(j=>j.date===date&&j.can_retry))return
   const area=$('dc-retry-area')
   area.innerHTML=`<form id="dc-retry" autocomplete="off" class="cl-action" data-date="${esc(date)}">
    <h3>Retry audit · ${esc(date)}</h3>${reason()}${submit('Review retry')} ${button('dismiss','Dismiss')}</form>`
   area.scrollIntoView({block:'nearest'})
   area.querySelector('input').focus({preventScroll:true})
  }
  function dayAction(form,fields){
   if(!canManage(data,active))return
   const policy=form.id==='dc-policy'
   const job=data.jobs.find(j=>j.date===form.dataset.date&&j.can_retry)
   if(!policy&&(!job||form.id!=='dc-retry'))return
   const reason=fields.get('reason').trim()
   if(reason.length<5)throw Error('Enter a reason with at least five characters.')
   const body=policy?{enabled:!data.enabled,version:data.version,reason}:{date:job.date,version:job.version,reason}
   const title=policy?(data.enabled?'Disable':'Enable')+' automatic audits for this account?':'Retry the audit for '+job.date+'?'
   review(form,title,'Reason · '+reason,async()=>{
    data=await request(api+(policy?'/policy':'/retry'),body,data.csrf)
    draw(policy?'Audit settings updated.':'Retry requested.')
   })
  }
  function caseAction(form,fields){
   const key=form.id.slice(3),importing=key==='import'
   const item=data.items.find(i=>i.id===Number(form.dataset.case))
   if(importing?!data.can_import:!item||!permitted(item,active).includes(key))return
   const statement=importing||key==='submit'
   const path=api+(importing?'/import':'/'+item.id+'/'+key)
   const body=statement?{as_of:data.as_of,revision:data.revision,version:data.version}:{}
   let title='Compare with the settled book?',description='Discrepancies will be recorded in this account. No financial entries will be created.'
   if(!importing){
    const note=fields.get('note').trim()
    if(note.length<5)throw Error('Enter an investigation note with at least five characters.')
    Object.assign(body,{case_version:item.version,note})
    let label
    if(key==='assign'){
     body.owner=fields.get('owner')
     label='Assign to '+body.owner
    }else if(key==='submit'){
     const approval=fields.get('approval_id')?.trim()
     const replacement=fields.get('replacement_batch_id')?.trim()
     if(replacement&&item.trade_batch_id){
      if(!/^[1-9][0-9]{0,9}$/.test(replacement)||Number(replacement)>2147483647)throw Error('Choose a positive matching batch ID.')
      body.replacement_batch_id=Number(replacement)
     }
     if(approval&&!item.trade_batch_id){
      if(!/^[1-9][0-9]{0,9}$/.test(approval)||Number(approval)>2147483647)throw Error('Choose a positive approved correction ID.')
      body.approval_id=Number(approval)
     }
     label='Submit for independent review'
    }else if(key==='review'){
     body.decision=fields.get('decision')
     if(body.decision==='approve'&&item.stale)throw Error('Return this case for a fresh statement.')
     label=body.decision==='approve'?'Approve resolution':'Return to investigator'
    }else if(key==='note')label='Save investigation note'
    else if(key==='reopen')label='Reopen investigation'
    else return
    title='Case #'+item.id+' · '+label+'?'
    description=(body.approval_id?'Approved correction #'+body.approval_id+' · ':'')+
     (body.replacement_batch_id?'Use corrected batch #'+body.replacement_batch_id+' · ':'')+note
   }
   review(form,title,description,async()=>{
    data=statement?await sendStatement(path,body,form.elements.csv_text,data.csrf,item?.trade_batch_id?tradeLimit:limit):await request(path,body,data.csrf)
    selection=data.item?.id||item?.id||null
    filters={}
    draw(data.message||'Inbox updated.')
   })
  }
  el.addEventListener('input',cancel)
  el.addEventListener('change',event=>{
   const field=event.target
   cancel()
   if(field.closest('#rc-filter')){
    filters[field.name]=field.value
    selection=null
    draw()
    el.querySelector('#rc-filter [name="'+field.name+'"]')?.focus({preventScroll:true})
   }else if(active&&field.type==='file')run(()=>fileChange(field,field.form.elements.csv_text.maxLength===tradeLimit?tradeLimit:limit))
  })
  el.addEventListener('submit',event=>{
   event.preventDefault()
   if(!active)return
   const form=event.target
   run(()=>{
    cancel()
    const fields=new FormData(form)
    fields.delete('csv_text')
    fields.delete('file')
    if(isDay)dayAction(form,fields)
    else caseAction(form,fields)
   })
  })
  el.addEventListener('click',event=>{
   const b=event.target.closest('[data-cl]')
   if(!b)return
   event.stopPropagation()
   const {cl:key,id}=b.dataset
   run(async()=>{
    const job=confirmJob
    cancel()
    if(key==='case'){
     selection=Number(id)
     draw()
     const area=$('rc-detail')
     area.focus({preventScroll:true})
     area.scrollIntoView({block:'start'})
     return
    }
    if(!active)return
    if(key==='batch')return tradeDesk.openBatch(id)
    if(key==='confirm'&&job)await job()
    else if(key==='refresh')await refresh()
    else if(key==='retry')retry(id)
    else if(key==='dismiss')$('dc-retry-area').replaceChildren()
   })
  })
  run(refresh)
 }
 return {view,start,openCase,detailTable,tradeFile,tradeLimit,fileChange,time}
})()
