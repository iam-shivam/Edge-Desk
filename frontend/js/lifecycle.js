'use strict'
const lifecycleDesk=(()=>{
 const {view,live,request,cash,pnl,badge,nav,save}=ops
 const base='/api/v1/paper/lifecycle'
 const btn=(key,label,primary=false)=>`<button type="button" data-lc="${esc(key)}" class="${primary?'ops-primary':''}">${esc(label)}</button>`
 const select=(id,label,items,value)=>`<label>${label}<select id="lc-${id}">${items.map(([k,v])=>`<option value="${esc(k)}" ${k===value?'selected':''}>${esc(v)}</option>`).join('')}</select></label>`
 const when=t=>new Date(t).toLocaleString('en-IN',{timeZone:'Asia/Kolkata',hour12:false,day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',second:'2-digit'})
 const amt=(k,v)=>k==='INR'?cash(v||0):String(v||0)
 const item=(label,value,detail)=>`<div class="lc-stat"><small>${label}</small><strong>${value}</strong><small>${detail}</small></div>`
 const phase=r=>badge(r.phase.replaceAll('_',' '),r.phase==='CURRENT'?'ok':['DRIFT','DEAD_LETTER'].includes(r.phase)?'bad':'due')
 const descriptions={
  interrupt:'After the next event is committed, pause before its acknowledgement. Resume to confirm it without posting it twice.',
  reject:'Reject the next event three times, then quarantine it. Later events will wait until you retry.',
  resume:'Clear the drill or retry the blocked event. A committed change will only be acknowledged.',
  rebuild:'Recompute this view from the verified journal. The original FIX session, settlements and Margin Centre balances stay unchanged.'
 }
 const names={interrupt:'Pause after commit',reject:'Simulate rejection',resume:'Resume delivery',rebuild:'Rebuild projection'}
 function summary(r){
  const t=r.risk
  return `<div class="lc-stats">
   ${item('Filled exposure',cash(t.market),'Open buy reserve '+cash(t.reserved))}
   ${item('Settled cash',cash(r.settled_cash),'Pending cash '+pnl(r.outstanding.INR||0))}
   ${item('Portfolio margin',cash(t.initial),'Maintenance '+cash(t.maintenance))}
   ${item('Available margin',pnl(t.available),'Paper equity '+cash(t.equity))}
  </div>`
 }
 function balances(r){
  const symbols=Array.from(new Set([...Object.keys(r.traded),...Object.keys(r.settled),...Object.keys(r.outstanding)])).filter(k=>k!=='INR').sort()
  const rows=[...symbols,'INR'].map(k=>{
   const [net,paid,open]=[r.traded,r.settled,r.outstanding].map(x=>x[k]||0)
   const ratio=paid*open<0?null:Math.abs(net)>0?Math.min(100,Math.round(100*Math.abs(paid/net))):0
   return [esc(k),amt(k,net),amt(k,paid),amt(k,open),ratio==null?badge('Adjustment','due'):net?`<div class="lc-progress"><progress value="${ratio}" max="100" aria-label="${esc(k)} delivered"></progress><span>${ratio}%</span></div>`:'—']
  })
  return `<div class="lc-split"><section><div class="row"><h2>Delivery progress</h2>${badge('Net movements')}</div>
    <p>Filled value equals settled plus outstanding. Delivery changes the settled balance without adding exposure again.</p>
    ${table(['Asset','Effective','Settled','Outstanding','Delivered'],rows)}
    <div class="lc-key"><small><i></i>Settled</small><small><i></i>Outstanding</small><small>INR excludes opening cash</small></div>
   </section><section><h2>Risk at paper marks</h2>
    ${[['Realized P&L',pnl(r.risk.realized)],['Unrealized P&L',pnl(r.risk.unrealized)],['Exposure with open buys',cash(r.risk.exposure)],['Maintenance deficit',cash(r.risk.shortfall)]].map(([k,v])=>`<div class="lc-line"><span>${k}</span><strong>${v}</strong></div>`).join('')}
    <small>Uses the portfolio model with default limits and no pledged collateral. Margin Centre stays independent.</small>
   </section></div>`
 }
 function positions(r){
  return `<section><div class="row"><h2>Order register</h2><small>Trade group = session and order ID</small></div>
   ${table(['Order','Instrument','Side','Filled / total','Status','Mark','Trace'],Object.values(r.orders).map(o=>[
    esc(o.id),esc(o.symbol),o.side==='1'?'Buy':'Sell',o.filled+' / '+o.qty,badge(o.status),cash(r.marks[o.symbol]),btn('trace-'+o.id,'Trace order')
   ]),'No captured orders in this session.')}</section>`
 }
 function flow(r){
  return `<section class="lc-flow"><div class="row"><h2>Event processing</h2>${phase(r)}</div>
   <div class="lc-rail">${[['Published',r.tail],['Applied',r.applied],['Acknowledged',r.ack]].map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('')}</div>
   <div class="lc-checks">${Object.entries(r.checks).map(([k,v])=>badge(k+(v==null?' · archive':v?' · matched':' · check'),v==null?'':v?'ok':'bad')).join('')}</div>
   ${r.tail>r.ack?`<p>${r.tail-r.ack} event(s) await acknowledgement. Balances show the applied prefix. Source checks compare the complete journal.</p>`:''}
  </section>`
 }
 function timeline(r,filter,limit=50){
  const ids=[...new Set(r.timeline.flatMap(x=>x.orders))].sort()
  const rows=r.timeline.filter(e=>!filter||e.orders.includes(filter)).reverse()
  return `<section><div class="row"><h2>Trade timeline</h2>${select('order','Filter by order',[['','All orders'],...ids.map(k=>[k,k])],filter)}</div>
   <p>Newest first · Batch movements are net totals across all linked fills. A reversal retains its first execution ID.</p>
   <ol class="lc-events">${rows.slice(0,limit).map(e=>{
     const movement=Object.entries(e.movement).map(([k,v])=>amt(k,v)+(k==='INR'?'':' '+esc(k))).join(' · ')
     return `<li><div class="lc-seq">#${e.seq}</div><div><strong>${esc(e.label)}</strong>
      <small>${when(e.created)} IST · v${e.version}${e.root?' · Original '+esc(e.root):''}${e.reference?' · Replaces '+esc(e.reference):''}</small>
      ${e.roots?.length?`<small>Trades · ${e.roots.map(esc).join(', ')}</small>`:''}${e.reason?`<small>${esc(e.reason)}</small>`:''}</div>
      <span>${movement||e.orders.map(esc).join(', ')||'—'}</span>
      ${e.seq<=r.ack?badge('Acknowledged','ok'):e.seq<=r.applied?badge('Awaiting ack','due'):badge('Queued','due')}</li>`
    }).join('')}</ol>${!rows.length?'<p>No matching events yet.</p>':''}
    ${rows.length>limit?btn('more','Show older events'):''}</section>`
 }
 function recovery(r,edit){
  const active=r.fault||r.attempts
  const controls=r.checks.Checkpoint===false?['rebuild']:active?['resume','rebuild']:r.ack===r.tail&&r.phase!=='DRIFT'?['interrupt','reject','rebuild']:['rebuild']
  return `<section><div class="row"><h2>Delivery recovery</h2><small>Current failures · ${r.attempts} / 3</small></div>
   <p>Drills affect only this paper projection. After arming one, return to FIX or clearing and create a change. Other sessions keep processing.</p>
   ${controls.map(k=>`<div class="lc-remedy"><div><strong>${names[k]}</strong><small>${descriptions[k]}</small></div>${edit&&r.epoch?btn('review-'+k,'Review',k==='resume'):''}</div>`).join('')}
   </section><section><h2>Recovery history</h2>${table(['Version','Time · IST','Action','Acknowledged through'],r.actions.map(x=>[x.version,when(x.created),esc(names[x.action]),x.cursor]),'No recovery actions recorded.')}</section>`
 }
 function markup(r,online,tab='overview',filter='',pending=null,limit=50){
  const session=r.archives.length?select('session','FIX session',[['','Current session'],...r.archives.map(k=>[k,'Archive · '+k.slice(0,8)])],r.archived?r.epoch:''):''
  const warning=r.error||({paused:'Projection committed. Resume to acknowledge it.',interrupt:'Pause after commit is armed.',reject:'Rejection drill is armed.'})[r.fault]||''
  return `<div class="row"><div class="actions">${badge(online?'Paper only':'Recorded example','due')}<small>${r.epoch?'Session '+esc(r.epoch.slice(0,8)):'No active session'}</small><small id="lc-live"></small></div>
    <div class="actions">${session}${nav(49,'FIX gateway')+nav(50,'Clearing')+nav(51,'Margin Centre')+nav(53,'Financial history')+btn('export','Export')+(online?btn('refresh','Refresh'):'')}</div></div>
    <p>${online?'One view of simulated orders, corrections, settlement and margin. No broker connection.':'40 INFY at ₹100 · Half the trade has settled. The entire 40-share position still counts towards risk.'}</p>
    <div role="alert"></div><div role="status" aria-live="polite"></div>
    ${online&&!r.worker?'<section class="ops-error">Worker offline. Balances update when it resumes.</section>':''}
    ${r.phase==='DRIFT'?'<section class="ops-error">Balances differ. The verified event history is shown. Review the source before rebuilding.</section>':''}
    ${warning?`<section class="lc-warn row"><strong>${esc(warning)} · ${esc(r.phase.replaceAll('_',' '))}</strong>${btn('recovery','Open recovery')}</section>`:''}
    ${pending?`<section tabindex="-1" class="ops-review" id="lc-review"><h2>${names[pending.action]}</h2><p>${descriptions[pending.action]}</p>
       <div class="actions">${btn('confirm','Confirm simulation',true)+btn('back','Back')}</div></section>`:''}
    ${!r.tail?`<section><h2>Start a paper trade</h2><p>Open FIX gateway, log on and submit the default INFY order. Then lock the batch in Clearing and deliver 50% to compare settled and outstanding shares.</p>${nav(49,'Open FIX gateway')}</section>`:''}
    ${summary(r)}
    <div class="lc-tabs">${['overview','timeline','recovery'].map(k=>`<button type="button" data-lc="${k}" aria-pressed="${tab===k}">${k==='timeline'?'Timeline · '+r.tail:k==='overview'?'Overview':'Recovery'}</button>`).join('')}</div>
    ${tab==='overview'?balances(r)+flow(r)+positions(r):tab==='timeline'?timeline(r,filter,limit):flow(r)+recovery(r,online&&!pending)}`
 }
 async function start(){
  const root=$('ops-52'),online=live()
  root.classList.add('lc')
  let r,socket,pending=null,tab='overview',filter='',busy=false,changed=false,limit=50,revision=-1,timer
  const find=q=>root.querySelector(q)
  function liveStatus(){
   if(find('#lc-live'))find('#lc-live').textContent=changed?'Changed · refresh':socket?.readyState===1?'Connected':'Polling'
  }
  function paint(){
   root.innerHTML=markup(r,online,tab,filter,pending,limit)
   for(const grid of root.querySelectorAll('.scroll table')){
    const labels=Array.from(grid.querySelectorAll('th'),n=>n.textContent)
    grid.querySelectorAll('tbody tr').forEach(row=>Array.from(row.cells).forEach((td,i)=>td.dataset.label=labels[i]))
   }
   if(online)liveStatus()
   if(pending)find('#lc-review').focus()
  }
  function error(e){
   const target=find('[role=alert]')||root
   target.innerHTML=`<div class="ops-error">${esc(e.message)} ${btn('refresh','Refresh')}</div>`
   target.scrollIntoView({block:'nearest'})
  }
  async function loadBook(epoch=r?.archived?r.epoch:'',body){
   if(busy||!online||!root.isConnected)return
   busy=true;changed=false
   if(body)root.setAttribute('data-mutating','')
   try{
    const data=await request(base+(epoch&&!body?'?epoch='+encodeURIComponent(epoch):''),body,r?.csrf)
    if(r?.epoch!==data.epoch){filter='';limit=50}
    r=data;pending=null;paint()
    if(body)find('[role=status]').textContent=(r.replayed?'Already recorded · ':'Recorded · ')+names[body.action]
   }catch(e){error(e)}
   finally{busy=false;root.removeAttribute('data-mutating')}
  }
  root.addEventListener('change',e=>{
   if(e.target.id==='lc-order'){filter=e.target.value;limit=50;paint()}
   if(e.target.id==='lc-session'&&!busy){pending=null;loadBook(e.target.value)}
  })
  root.addEventListener('click',e=>{
   const key=e.target.closest('button')?.dataset.lc
   if(!key||busy)return
   if(key==='refresh'){pending=null;return loadBook()}
   if(key==='export'){
    const {csrf,...data}=r
    return save('paper-lifecycle.json',JSON.stringify(data,null,2),'application/json')
   }
   if(key==='confirm'&&pending&&online)return loadBook(pending.epoch,pending)
   if(key==='back'){pending=null;return changed?loadBook():paint()}
   if(pending)return
   if(key.startsWith('review-')&&online&&r.epoch){
    pending={action:key.slice(7),epoch:r.epoch,expected:r.version}
   }else if(key.startsWith('trace-')){
    tab='timeline';filter=key.slice(6);limit=50
   }else if(key==='more')limit+=50
   else if(['overview','timeline','recovery'].includes(key)){tab=key;filter='';limit=50}
   paint()
  })
  if(!online){
   if(!D.lifecycleExample){root.innerHTML=ops.launch();return}
   r=D.lifecycleExample;paint();return
  }
  function close(){
   clearInterval(timer)
   if(socket){socket.onmessage=socket.onclose=null;socket.close();socket=null}
   window.removeEventListener('pagehide',close)
  }
  function connect(){
   if(!window.WebSocket||!root.isConnected)return
   const u=new URL(accessDesk.prefix+'/ws/v1/lifecycle',location.href)
   u.protocol=u.protocol==='https:'?'wss:':'ws:'
   socket=new WebSocket(u)
   socket.onopen=liveStatus
   socket.onmessage=e=>{
    const next=JSON.parse(e.data).revision
    if(next!==revision){
     revision=next;changed=true
     if(!busy&&!pending)loadBook()
     else liveStatus()
    }
   }
   socket.onclose=()=>{if(root.isConnected)liveStatus()}
  }
  await loadBook('')
  if(!root.isConnected)return
  window.addEventListener('pagehide',close)
  connect()
  timer=setInterval(()=>{
   if(!root.isConnected){close();return}
   const disconnected=!socket||socket.readyState===3
   if(!busy&&!pending&&!document.hidden&&(disconnected||changed))loadBook()
   if(disconnected)connect()
  },4000)
 }
 return {view,start,markup}
})()
