'use strict'
const financialDesk=(()=>{
 const {view,live,request,cash,pnl,badge,nav,save}=ops
 const base='/api/v1/paper/accounting'
 const btn=(id,text,primary=false)=>`<button type="button" data-fin="${esc(id)}" class="${primary?'ops-primary':''}">${esc(text)}</button>`
 const when=t=>t?new Date(t).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',hour12:false,hour:'2-digit',minute:'2-digit',second:'2-digit'})+' IST':'—'
 const option=(k,v,selected)=>`<option value="${esc(k)}" ${selected?'selected':''}>${esc(v)}</option>`
 const price=(asset,n)=>asset==='INR'?cash(n||0):String(n||0)
 const delta=n=>n?pnl(n):'<span class="fi-muted">—</span>'
 const labels={cash:'Trade cash',cost:'Position cost',market:'Market value',equity:'Equity',realized:'Realized P&L',unrealized:'Unrealized P&L',initial:'Initial margin',reserved:'Open buy reserve',available:'Available margin',settled_cash:'Settled cash'}
 const rules={
  events:['Event sequence','Verify the lifecycle journal against a trusted backup.'],
  checkpoint:['Worker checkpoint','Review the lifecycle source and rebuild the projection if it verifies.'],
  boundaries:['Transaction times','Verify the financial history and its original transaction boundaries.'],
  ledger:['Double-entry ledger','Check opening capital, debit and credit accounts, and order reservations.'],
  delivery:['Delivery receipts','Review duplicate postings, failed deliveries and batch membership.'],
  clearing:['Clearing journal','Compare the cleared executions to the FIX drop copy.'],
  broker:['FIX positions and cash','Inspect the session and its simulated order balances.'],
  balances:['Cash and inventory','Compare deliveries plus obligations with economic holdings.'],
  closes:['Saved closes','Preserve the affected reports and verify a backup before recovery.']
 }
 const status=s=>badge(({OK:'Verified',BLOCKED:'Blocked',PENDING:'Catching up',EMPTY:'No trades'})[s]||s,s==='OK'?'ok':s==='BLOCKED'?'bad':'due')
 const known=c=>`#${c.seq} · ${when(c.recorded)}${c.legacy?' · upgrade baseline':''}`
 function header(r,online){
  const archive=r.archives.length?`<label>Session <select id="fi-session">${option('','Current',!r.archived)}${r.archives.map(k=>option(k,'Archive '+k.slice(0,8),k===r.epoch)).join('')}</select></label>`:''
  return `<div class="row"><div class="actions">${badge(online?'Paper only':'Recorded example','due')}${status(r.status)}<small id="fi-live">${r.archived?'Archive':''}</small></div>
   <div class="actions">${archive}${nav(52,'Trade lifecycle')+nav(50,'Clearing')+btn('export','Export JSON')+(online?btn('refresh','Refresh'):'')}</div></div>
   <div role="alert"></div><div role="status" aria-live="polite"></div>
   ${!online?'<p>40 INFY settled at ₹100. A correction the next day changes the price to ₹99.95. Compare the saved close with the corrected book.</p>':''}
   ${online&&!r.worker?'<div class="ops-error">Background monitor offline. This view checks the book on each read.</div>':''}`
 }
 function integrity(r){
  const failed=Object.entries(r.checks).filter(([,v])=>v===false)
  return `<section><div class="row"><h2>Financial integrity</h2><small>Last automatic scan · ${when(r.last_scan)}</small></div>
   ${failed.map(([k])=>`<div class="ops-error"><strong>${esc(rules[k]?.[0])}</strong> · ${esc(rules[k]?.[1])}</div>`).join('')}
   <div class="fi-rules">${Object.entries(rules).map(([k,[name]])=>{
    const v=r.checks[k]
    return `<div><span>${esc(name)}</span>${v===true?badge('Passed','ok'):v===false?badge('Check','bad'):badge(v===null?'Archived':'Unavailable','due')}</div>`
   }).join('')}</div>
   <small>Checks run on the latest journal and saved closes. Archived sessions retain clearing records. The original broker ledger is only available for the active session.</small></section>
   <section><h2>Monitor history</h2>
   ${table(['Changed at','State','Events','Findings'],r.history.map(x=>[when(x.checked),status(x.status),x.seq,esc(x.failed.map(k=>rules[k]?.[0]||k).join(', ')||'—')]),'No state changes recorded yet.')}</section>`
 }
 function savedClose(r){return r.closes.find(c=>c.day===r.day)}
 function controls(r,online){
  const chosen=savedClose(r)
  const times=r.cuts.slice().reverse().map(c=>option(c.seq,known(c),r.through===c.seq)).join('')
  return `<section class="fi-filter">${online?`<form id="fi-query">
   <label>Effective day · IST<input name="day" aria-label="Effective day" type="date" value="${esc(r.day)}" required></label>
   <label>Recorded time · IST<select name="through">${option('','Saved close or end of day',false)}${times}${r.cuts[0].legacy?'':option(0,'Before the first transaction',!r.through)}</select></label>
   <button type="submit" class="ops-primary">Compare</button>
   ${chosen?btn('saved-'+r.day,'Use saved close'):r.status==='OK'?btn('review','Save close'):''}
   </form>`:`<div class="row"><strong>Effective day · ${esc(r.day)}</strong><span>As known at ${when(r.cuts.find(c=>c.seq===r.through)?.recorded)}</span></div>`}
   <small>${chosen?'Saved close through event #'+chosen.through+'. ':''}The effective day sets the book date. The recorded time limits what was known. Restated values include later corrections to that day.</small>
   ${r.cuts[0].legacy?'<p>Earlier events were imported together. Knowledge times begin at the upgrade baseline.</p>':''}</section>`
 }
 function comparison(r){
  const a=r.original,b=r.revised
  const symbols=[...new Set([...Object.keys(a.positions),...Object.keys(b.positions),...Object.keys(a.settled),...Object.keys(b.settled),...Object.keys(a.outstanding),...Object.keys(b.outstanding),'INR'])]
  const assets=symbols.map(k=>[esc(k),k==='INR'?cash(a.totals.cash):price(k,a.positions[k]?.qty),k==='INR'?cash(b.totals.cash):price(k,b.positions[k]?.qty),price(k,b.settled[k]),price(k,b.outstanding[k])])
  return `<div class="fi-stats">${['cost','cash','settled_cash','equity'].map(k=>`<div><small>${labels[k]}</small><strong>${cash(b.totals[k])}</strong>${r.delta[k]?delta(r.delta[k]):'<small>Unchanged</small>'}</div>`).join('')}</div>
   <div class="fi-pair"><section><div class="row"><h2>Close comparison</h2><small>${esc(r.day)} · INR</small></div>
    ${table(['Measure','Known #'+r.through,'Restated #'+r.tail,'Change'],Object.entries(labels).map(([k,name])=>[name,cash(a.totals[k]),cash(b.totals[k]),delta(r.delta[k])]))}
   </section><section><div class="row"><h2>Later information</h2>${badge(String(r.changes.length)+(r.changes.length===1?' event':' events'))}</div>
    ${r.changes.length?`<ol class="fi-changes">${r.changes.slice().reverse().slice(0,40).map(e=>`<li><div class="row"><strong>#${e.seq} · ${esc(e.kind)}</strong>${delta(e.movement.INR)}</div>
    <small>${e.root?'Trade '+esc(e.root)+' · ':''}Effective ${esc(e.effective)}</small><small>Recorded ${when(e.recorded)}</small>
    ${Object.entries(e.movement).filter(([k])=>k!=='INR').map(([k,v])=>`<small>${esc(k)} · ${esc(v)} shares</small>`).join('')}</li>`).join('')}</ol>`:'<p>Both views use the same facts for this day. Choose an earlier recorded time to see changes.</p>'}
    <small>Newest 40 entries shown. The export contains all changes. Delivery amounts move settled balances only.</small>
    <h3>Reconciliation</h3><p>${r.status==='OK'?'Checks passed for the current journal and saved closes.':'The worker is still processing the latest journal.'}</p>
    ${btn('checks','View checks')}</section></div>
    <section><h2>Positions and delivery</h2>${table(['Asset','Known','Restated','Settled movement','Outstanding'],assets)}
    <small>Trade cash includes opening funds. Settled movement excludes opening funds. Values use simulated prices and the default paper margin model.</small></section>`
 }
 function markup(r,online,tab='compare',review=false){
  const top=header(r,online)
  if(r.status==='EMPTY')return top+`<section><h2>Start a paper history</h2><p>Log on to the FIX simulator and send an INFY order. Return here to save a close, compare corrections and review the automatic checks.</p>${nav(49,'Open FIX gateway')}</section>`
  if(r.status==='BLOCKED')return top+'<div class="ops-error">Verification failed. Financial totals and new closes are blocked. Source trades are unchanged.</div>'+integrity(r)
  const tabs=`<div class="fi-tabs">${[['compare','Compare'],['checks','Integrity checks'],['saved','Saved closes · '+r.closes.length]].map(([k,v])=>`<button type="button" data-fin="${k}" aria-pressed="${tab===k}">${v}</button>`).join('')}</div>`
  if(tab==='checks')return top+tabs+integrity(r)
  if(tab==='saved')return top+tabs+`<section><h2>Saved closing reports</h2><p>Each report keeps the facts known when it closed. A later correction leaves this copy intact.</p>${table(['Effective day','Recorded','Through','Source','Review'],r.closes.map(c=>[esc(c.day),when(c.created),'#'+c.through,c.automatic?'Daily close':'Reviewed',btn('saved-'+c.day,'Compare')]),'No closes saved yet.')}</section>`
  return top+tabs+controls(r,online)+(review?`<section id="fi-review" class="ops-review" tabindex="-1"><h2>Save the latest verified close?</h2>
   <p>${esc(r.day)} · through #${r.tail} · equity ${cash(r.revised.totals.equity)}. This saves the restated column permanently. Each session has one close per day.</p><div class="actions">${btn('confirm','Confirm close',true)+btn('back','Back')}</div></section>`:'')+comparison(r)
 }
 async function start(){
  const root=$('ops-53'), online=live(), find=q=>root.querySelector(q)
  root.classList.add('fi')
  let data,query={},tab='compare',review=false,dirty=false,busy=false,changed=false,socket,timer,version,closed=false
  function connection(){
   if(!online||!find('#fi-live'))return
   find('#fi-live').textContent=changed?'Updates available':socket?.readyState===1?'Connected':'Polling'
  }
  function render(){
   root.innerHTML=markup(data,online,tab,review)
   for(const grid of root.querySelectorAll('.scroll table')){
    const labels=Array.from(grid.querySelectorAll('th'),n=>n.textContent)
    grid.querySelectorAll('tbody tr').forEach(row=>Array.from(row.cells).forEach((td,i)=>td.dataset.label=labels[i]))
   }
   connection()
   if(review)find('#fi-review')?.focus()
  }
  async function load(next=query,body){
   if(!online||busy||closed||!root.isConnected)return
   busy=true;changed=false
   if(body)root.setAttribute('data-mutating','')
   try{
    const qs=new URLSearchParams(next).toString()
    const result=await request(base+(qs&&!body?'?'+qs:''),body,data?.csrf)
    if(!root.isConnected)return
    data=result;query=next;review=false;dirty=false
    render()
    if(body)find('[role=status]').textContent=data.replayed?'This close was already saved.':'Closing report saved.'
   }catch(err){
    review=false
    const el=find('[role=alert]')||root
    if(data){
     if(find('#fi-review'))find('#fi-review').remove()
     if(find('#fi-session'))find('#fi-session').value=data.archived?data.epoch:''
    }
    el.innerHTML=`<div class="ops-error">${esc(err.message)} ${btn('refresh','Refresh')}</div>`
    el.scrollIntoView({block:'nearest'})
   }finally{busy=false;root.removeAttribute('data-mutating');connection()}
  }
  const scope=()=>data?.archived?{epoch:data.epoch}:{}
  root.addEventListener('input',e=>{if(e.target.closest('#fi-query'))dirty=true})
  root.addEventListener('change',e=>{
   if(e.target.id==='fi-session'&&!busy){tab='compare';load(e.target.value?{epoch:e.target.value}:{})}
   if(e.target.name==='day')find('[name=through]').value=''
  })
  root.addEventListener('submit',e=>{
   if(e.target.id!=='fi-query')return
   e.preventDefault()
   const {day,through}=Object.fromEntries(new FormData(e.target))
   load({...scope(),day,...(through!==''?{through}:{})})
  })
  root.addEventListener('click',e=>{
   const k=e.target.closest('button')?.dataset.fin
   if(!k||busy)return
   if(k==='refresh')return load()
   if(!data)return
   if(k==='export'){
    const {csrf,...exported}=data
    return save('financial-history.json',JSON.stringify(exported,null,2),'application/json')
   }
   if(k==='confirm'&&review&&online){
    return load({...scope(),day:data.day},{epoch:data.epoch,day:data.day,expected:data.tail})
   }
   if(k==='back'){review=false;return changed?load():render()}
   if(review)return
   if(k.startsWith('saved-')){
    tab='compare';dirty=false
    return online?load({...scope(),day:k.slice(6)}):render()
   }
   if(k==='review'&&online&&data.status==='OK'){
    if(dirty||changed){
     find('[role=status]').textContent='Compare the selected date or refresh before saving a close.'
     return
    }
    review=true
   }else if(['compare','checks','saved'].includes(k)){
    tab=k;dirty=false
    if(changed)return load()
   }
   render()
  })
  if(!online){
   if(!D.accountingExample){root.innerHTML=ops.launch();return}
   data=D.accountingExample;render();return
  }
  function close(){
   closed=true;clearInterval(timer)
   if(socket){socket.onclose=socket.onmessage=socket.onopen=null;socket.close()}
   window.removeEventListener('pagehide',close)
  }
  function connect(){
   if(!window.WebSocket||closed)return
   const link=new URL(accessDesk.prefix+'/ws/v1/lifecycle',location.href)
   link.protocol=link.protocol==='https:'?'wss:':'ws:'
   socket=new WebSocket(link)
   socket.onopen=socket.onclose=connection
   socket.onmessage=e=>{
    const revision=JSON.parse(e.data).revision
    if(version!==revision){
     changed=true;version=revision
     if(!busy&&!dirty&&!review)load()
     else connection()
    }
   }
  }
  await load()
  if(!root.isConnected)return
  window.addEventListener('pagehide',close)
  connect()
  timer=setInterval(()=>{
   if(!root.isConnected){close();return}
   const disconnected=!socket||socket.readyState===3
   if(!busy&&!dirty&&!review&&!document.hidden&&(changed||disconnected||data?.status==='PENDING'))load()
   if(disconnected)connect()
  },4000)
 }
 return {view,start,markup}
})()
