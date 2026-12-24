'use strict'
// No announcement, mark, or entitlement data is shared between account views.
const servicingDesk=(()=>{
 const {view,live,cash,pnl,actions,badge,nav,opt,request,save,warn}=ops
 const {detailTable,time,fileChange}=closeDesk
 const eventsTab=34,navTab=35
 const header='reference,symbol,kind,announcement_date,ex_date,record_date,payment_date,amount_inr,numerator,denominator'
 const limit=65536
 const kinds={DIVIDEND:'Dividend',BONUS:'Bonus issue',SPLIT:'Stock split'}
 const states={scheduled:'Scheduled',review:'Needs review',ineligible:'Ineligible',frozen:'Awaiting approval',approved:'Approved',paid:'Paid',cancelled:'Cancelled'}
 const verbs={amend:'Amend terms',cancel:'Cancel event',freeze:'Check eligibility',approve:'Approve payment',return:'Return for review',process:'Process payment',reconcile:'Compare credit'}
 const tones={review:'bad',frozen:'due',ineligible:'due',approved:'ok',paid:'ok'}
 const metric=(label,value,hint)=>`<div class="cl-metric"><small>${label}</small><strong>${value}</strong><small>${hint}</small></div>`
 const metrics=(...cells)=>`<div class="cl-metrics">${cells.join('')}</div>`
 const title=(label,right='')=>`<div class="row cl-heading"><h2>${label}</h2>${right}</div>`
 const button=(key,label,id='',cls='')=>`<button type="button" data-sv="${key}" data-id="${esc(id)}" class="${cls}">${label}</button>`
 const submit=label=>`<button type="submit" class="ops-primary">${label}</button>`
 const row=(label,value)=>`<div><span>${label}</span><strong>${value}</strong></div>`
 const percent=x=>Number.isFinite(x)?`<span class="${x===0?'':x>0?'up':'down'}">${x>0?'+':''}${n(x,3)}%</span>`:'—'
 const dayFormatter=new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'})
 const day=x=>x&&isFinite(Date.parse(x))?dayFormatter.format(new Date(x)):'—'
 const status=item=>badge(states[item.status]||item.status,tones[item.status])
 const amount=value=>Number.isSafeInteger(value)?(value/100).toFixed(2):''
 function paise(value,zero=false){
  const str=String(value).trim()
  if(!/^\d{1,13}(?:\.\d{1,2})?$/.test(str))throw Error('Enter rupees with no more than two decimal places.')
  const [whole,fraction='']=str.split('.')
  const raw=Number(whole+fraction.padEnd(2,'0'))
  if(!Number.isSafeInteger(raw)||(!zero&&!raw))throw Error('Enter a positive amount in rupees.')
  return raw
 }
 function banner(data,active,links){
  const {org,account}=document.body.dataset
  const who=data.team?`<code>${esc(org||'home')} / ${esc(account||'main')}</code>`:badge('Personal')
  return `<div class="row ops-top">${actions((active?who:badge('Fictional example','due'))+'<small>'+day(data.today)+' · IST</small>')}
   ${actions(links+(active?button('refresh','Refresh'):''))}</div>`+
   (active?'':notice('Read-only fictional example. Start <code>PaperDesk.cmd</code> or <code>TeamDesk.cmd</code> to use your own account.'))
 }
 function demoEvents(){
  const today='2025-02-14'
  function example(id,symbol,kind,record_date,payment_date,status,values){
   return {id,symbol,kind,reference:'DEMO-'+symbol+'-'+id,announcement_date:'2025-01-16',record_date,payment_date,
    ex_date:record_date,status,version:2,maker:'Maya',actions:[],history:[{action:'import',actor:'Maya',
     at:'2025-01-16T12:30:00+05:30',note:'Verified announcement terms.'}],...values}
  }
  return {today,items:[
   example(1,'INFY','DIVIDEND','2025-02-12','2025-02-20','frozen',{held:100,amount:500,cash_delta:50000,share_delta:0}),
   example(2,'RELIANCE','SPLIT','2025-02-18','2025-02-19','scheduled',{numerator:2,denominator:1}),
   example(3,'TCS','BONUS','2025-02-10','2025-02-14','approved',{held:24,numerator:1,denominator:2,share_delta:12,cash_delta:0,checker:'Dev'}),
   example(4,'HDFCBANK','DIVIDEND','2025-02-03','2025-02-07','paid',{held:50,amount:1000,cash_delta:50000,share_delta:0,reported_cash:45000,reported_shares:0,checker:'Dev'})
  ]}
 }
 function demoNAV(){
  const today='2025-02-14',initial=50000000
  const history=[50100000,50350000,50270000,50950000,51000000,51400000,51200000,51500000,51700000].map((nav,i,a)=>({
   id:i+1,as_of:'2025-02-'+String([3,4,5,6,7,10,11,12,13][i]).padStart(2,'0'),actor:'Maya',nav,pnl:nav-initial,
   performance:{total_return_pct:100*(nav/initial-1),return_pct:100*(nav/(a[i-1]||initial)-1)}
  })).reverse()
  const positions=[
   {symbol:'INFY',qty:100,delivered_qty:100,mark:176500,cost:16650000,market_value:17650000,dividend_receivable:50000,unrealized:1000000,pnl:1050000},
   {symbol:'TCS',qty:40,delivered_qty:40,mark:418000,cost:16000000,market_value:16720000,unrealized:720000,pnl:720000},
   {symbol:'RELIANCE',qty:90,delivered_qty:80,mark:127000,cost:11500000,market_value:11430000,unrealized:-70000,pnl:-70000}
  ].map(p=>({extra_qty:0,mark_source:'simulated',pending_qty:p.qty-p.delivered_qty,dividend_receivable:0,realized:0,...p,income:p.dividend_receivable||0}))
  const attribution=[['INFY',200000,50000],['TCS',70000,0],['RELIANCE',-70000,0]].map(([symbol,price_pnl,income])=>({
   symbol,price_pnl,income,pnl:price_pnl+income,realized:0,unrealized:price_pnl,contribution_pct:100*(price_pnl+income)/51700000}))
  positions.push({symbol:'HDFCBANK',qty:0,delivered_qty:0,pending_qty:0,extra_qty:0,mark_source:'closed',cost:0,market_value:0,realized:200000,unrealized:0,dividends:50000,income:50000,pnl:250000})
  const nav=51950000,change=100*(nav/51700000-1)
  return {today,history,report:{as_of:today,nav,initial,complete:true,warnings:[],settled_cash:7300000,receivable:0,payable:1200000,
   net_cash:6100000,market_value:45800000,dividend_receivable:50000,dividends:50000,adjustments:0,income:100000,
   positions,realized:200000,unrealized:1650000,price_pnl:1850000,pnl:1950000,
   performance:{start_date:'2025-02-13',start_nav:51700000,flow:0,pnl:250000,price_pnl:200000,income:50000,
    return_pct:change,total_return_pct:3.9,drawdown_pct:0,max_drawdown_pct:-0.389,attribution}}}
 }
 function terms(x){
  if(x.kind==='DIVIDEND')return cash(x.amount)+' per share'
  return n(x.numerator)+' '+(x.kind==='BONUS'?'additional':'new')+' for '+n(x.denominator)
 }
 const benefit=x=>['scheduled','cancelled'].includes(x.status)?'—':
  x.kind==='DIVIDEND'?cash(x.cash_delta):Number.isFinite(x.share_delta)?n(x.share_delta)+' shares':'—'
 function eventMetrics(d){
  const unpaid=d.items.filter(x=>['frozen','approved'].includes(x.status))
  const due=unpaid.filter(x=>x.payment_date<=d.today)
  return metrics(
   metric('Event register',n(d.items.length),n(d.items.filter(x=>x.status==='scheduled').length)+' scheduled'),
   metric('Dividend receivable',cash(unpaid.reduce((v,x)=>v+(x.cash_delta||0),0)),'Unpaid · eligibility frozen'),
   metric('Due by today',n(due.length),n(due.filter(x=>x.status==='approved').length)+' approved to post'),
   metric('Awaiting approval',n(d.items.filter(x=>x.status==='frozen').length),n(d.items.filter(x=>x.status==='review').length)+' need review'))
 }
 function intake(d){
  const recent=nseUI.result?.actions?nseUI.result:D.nse?.research
  const records=d.symbols.includes(recent?.symbol)?(recent.actions||[]).slice(0,30):[]
  const fromNSE=records.length?`<details id="sv-nse">
    <summary>Unverified NSE notices · ${esc(recent.symbol)}</summary>
    <p>Only the symbol, ex-date and detected action type can be copied. Confirm every field against the original notice.</p>
    ${detailTable(['Ex-date','Type','Purpose','Draft'],records.map((a,i)=>[day(a.date),esc(a.type),
      '<div class="cl-comment">'+esc(a.detail)+'</div>',button('suggest','Use notice',i)]))}</details>`:
    `<small>To prefill an announcement, first load a supported symbol in ${nav(10,'NSE research')}. Always check the original notice.</small>`
  return {records,symbol:recent?.symbol,html:`<section id="sv-new" class="cl-import">
   <details ${d.items.length?'':'open'}><summary>Register an event <span>Manual entry or CSV import</span></summary>
    ${fromNSE}
    ${editor(d)}
    <details><summary>Bulk import · 100 rows or fewer</summary>
     <form id="sv-import" autocomplete="off">
      <div class="cl-csv"><label>Choose a UTF-8 CSV<input type="file" accept=".csv,text/csv"></label>
       <label>Or paste CSV<textarea rows="4" name="csv_text" maxlength="${limit}" placeholder="${header}" spellcheck="false" required></textarea></label>
       <small>Use INR for dividends. Use whole numbers for share ratios. Unused cells should be blank. Limit 64 KiB.</small></div>
      ${actions(submit('Review CSV')+button('template','Download template'))}
     </form>
    </details>
   </details></section>`}
 }
 function editor(d,item={}){
  const kind=item.kind||'DIVIDEND'
  const date=(label,k)=>`<label>${label}<input type="date" name="${k}" value="${esc(item[k]||'')}" required></label>`
  return `<form id="${item.id?'sv-amend':'sv-manual'}" autocomplete="off" class="sv-editor">
   <div class="ops-fields">
    <label>Event reference<input name="reference" pattern="[A-Za-z0-9_\\-]{1,48}" maxlength="48" placeholder="INFY_DIV_01" required value="${esc(item.reference||'')}" ${item.id?'readonly':''}></label>
    <label>Symbol<select name="symbol" required>${opt('','Choose symbol',!item.symbol)+d.symbols.map(s=>opt(s,s,s===item.symbol)).join('')}</select></label>
    <label>Action<select name="kind" required>${opt('','Choose type',false)+Object.entries(kinds).map(([s,title])=>opt(s,title,kind===s)).join('')}</select></label>
    <div class="sv-terms">${termFields(kind,item)}</div>
   </div>
   <div class="ops-fields sv-dates">${date('Announced','announcement_date')+date('Ex-date','ex_date')+date('Record date','record_date')+date('Payment date','payment_date')}</div>
   <small>Dates are in IST. Use a unique reference for each announcement.</small>
   ${item.id?note():''}
   ${actions(submit(item.id?'Review amendment':'Review announcement'))}</form>`
 }
 function termFields(kind,item={}){
  if(kind==='DIVIDEND')return `<label>INR per share<input name="amount" inputmode="decimal" required placeholder="5.00" value="${amount(item.amount)}"></label>`
  if(!kind)return ''
  return ['numerator','denominator'].map((k,i)=>`<label>${i?'For every':kind==='BONUS'?'Additional':'New shares'}
     <input name="${k}" type="number" min="1" max="10000" required value="${esc(item[k]||'')}"></label>`).join('')
 }
 function note(){
  return '<label>Audit note<input name="note" placeholder="Reason for this decision" minlength="5" maxlength="200" required></label>'
 }
 function toCSV(form){
  const v=Object.fromEntries(new FormData(form))
  const ref=v.reference.trim().toUpperCase()
  if(!/^[A-Z0-9_-]{1,48}$/.test(ref))throw Error('Use a unique reference with letters, digits, underscores or hyphens.')
  const dates=[v.announcement_date,v.ex_date,v.record_date,v.payment_date]
  if(!dates.every((x,i)=>x&&(!i||x>=dates[i-1])))throw Error('Check the order of announcement, ex-date, record and payment dates.')
  const fields=v.kind==='DIVIDEND'?[amount(paise(v.amount)),'','']:['',v.numerator,v.denominator]
  if(!v.symbol||!kinds[v.kind])throw Error('Choose a supported symbol and action.')
  const row=[ref,v.symbol,v.kind,...dates,...fields].join(',')
  return {csv_text:header+'\n'+row+'\n',ref}
 }
 function calendar(item,today){
  const steps=[['Announced',item.announcement_date],['Ex-date',item.ex_date],['Record',item.record_date],['Payment',item.payment_date]]
  return `<ol class="sv-datestrip">${steps.map(([label,x])=>
   `<li class="${x<=today?'sv-past':''}"><small>${label}</small><strong>${day(x)}</strong></li>`).join('')}</ol>`
 }
 function register(d,filter,selected){
  const items=d.items.filter(x=>!filter||x.status===filter)
  return items.map(x=>`<button type="button" data-sv="event" data-id="${esc(x.id)}" aria-pressed="${x.id===selected}">
    <span class="row"><strong>${esc(x.symbol)}</strong>${status(x)}</span>
    <span class="row"><span>${esc(kinds[x.kind])}</span><small>${esc(x.reference)}</small></span>
    <span class="row"><small>Payment · ${day(x.payment_date)}</small><strong>${benefit(x)}</strong></span></button>`).join('')||
   '<p>No events in this view.</p>'
 }
 function detail(d,x,active){
  if(!x)return `<section>${title('Entitlement details')}<p>${d.items.length?'Select an event in the register.':'No corporate actions have been registered in this account.'}</p></section>`
  const available=active?(x.actions||[]).filter(a=>verbs[a]):[]
  const fraction=x.fraction_numerator?notice('Fractional share · '+n(x.fraction_numerator)+' / '+n(x.fraction_denominator)+'. Review the terms before processing.'):''
  const reason=(x.reason?`<p class="${x.status==='review'?'side-note':''}">${esc(x.reason)}</p>`:'')+fraction
  const audit=x.history||[]
  const reported=Number.isFinite(x.reported_cash)||Number.isFinite(x.reported_shares)
  const receipt=reported?`<div class="ops-spec">
    ${row('Reported credit',cash(x.reported_cash)+' · '+n(x.reported_shares)+' shares')}
    ${row('Reported less expected',pnl(x.reported_cash-x.cash_delta)+' · '+n(x.reported_shares-x.share_delta)+' shares')}
    ${x.case_id&&active&&d.team?row('Investigation',button('case','Case #'+esc(x.case_id)+' · '+esc(x.case_state?.replaceAll('_',' ')),x.case_id)):''}</div>`:''
  const log=audit.map(h=>`<li><div class="row"><strong>${esc(h.actor)} · ${esc(h.action)}</strong><small>${time(h.at)}</small></div>
    ${h.terms?`<small class="cl-evidence">${esc(h.terms.symbol)} · ${terms(h.terms)} · Record ${day(h.terms.record_date)} · Payment ${day(h.terms.payment_date)}</small>`:''}
    ${h.frozen?`<small class="cl-evidence">${n(h.frozen.held)} shares · Ledger r${n(h.frozen.revision)} · Book v${n(h.frozen.version)}</small>`:''}
    ${h.reported_cash!=null?`<small class="cl-evidence">Reported ${cash(h.reported_cash)} · ${n(h.reported_shares)} shares</small>`:''}
    ${h.note?'<p>'+esc(h.note)+'</p>':''}</li>`).join('')
  const instructions=x.status==='scheduled'&&!x.reason?'Eligible holdings are frozen after 16:00 IST on the record date.':
   x.status==='frozen'&&d.team?'An independent administrator or risk manager must approve this entitlement.':
   x.status==='approved'?'The local worker can post the approved benefit on or after its payment date.':''
  return `<section>${title(esc(x.symbol)+' · '+esc(kinds[x.kind]),status(x))}
    <small>${esc(x.reference)} · v${n(x.version)}</small>
    ${calendar(x,d.today)}
    <div class="sv-receipt">
     <div><small>Record-date shares</small><strong>${x.status==='scheduled'?'—':n(x.held)}</strong></div>
     <div><small>Terms</small><strong>${terms(x)}</strong></div>
     <div><small>${x.status==='paid'?'Posted':'Entitlement'}</small><strong>${benefit(x)}</strong></div></div>
    ${reason}${instructions?'<p>'+instructions+'</p>':''}
    <div class="ops-spec">${row('Submitted by',esc(x.maker))}${x.checker?row('Approved by',esc(x.checker)):''}
     ${x.settlement_version?row('Settlement entry','v'+n(x.settlement_version)):''}</div>
    ${receipt}
    ${x.case_id&&['open','investigating'].includes(x.case_state)?notice('Confirm the corrected cash and shares here. Then submit reference <strong>'+esc(x.reference)+'</strong> in the reconciliation inbox for independent review.'):''}
    ${actions(available.map(a=>button('action',verbs[a],a,['approve','reconcile','process'].includes(a)?'ops-primary':'')).join(''))}
    <div id="sv-action"></div>
    <details><summary>Event history · ${n(audit.length)}</summary><ol class="cl-log">${log}</ol></details>
   </section>`
 }
 function actionForm(d,x,key){
  if(key==='amend')return editor(d,x)
  const payments=key==='reconcile'?`<div class="ops-fields">
   <label>Cash received (₹)<input name="reported_cash" inputmode="decimal" value="${x.kind==='DIVIDEND'?'':'0'}" required></label>
   <label>Shares received<input name="reported_shares" type="number" min="0" max="100000000" value="${x.kind==='DIVIDEND'?'0':''}" required></label></div>`:''
  return `<form id="sv-command" data-operation="${key}" class="cl-action" autocomplete="off">
   <h3>${verbs[key]} · ${esc(x.reference)}</h3>${payments}${note()}${actions(submit('Review decision')+button('dismiss','Dismiss'))}</form>`
 }
 // Plot the actual valuation dates. Never substitute zero for a missing valuation.
 function trend(d,r,mode){
  const ratio=mode==='return'
  const value=x=>ratio?x.performance?.total_return_pct:x.nav
  const series=d.history.filter(x=>x.as_of<r.as_of).slice().reverse()
  if(r.complete)series.push(r)
  const points=series.filter(x=>Number.isFinite(value(x)))
  const controls=actions(button('curve','NAV','nav',!ratio?'active':'')+button('curve','Return','return',ratio?'active':''))
  const heading=title(ratio?'Linked return':'NAV history',controls)
  const earliest=points[0],last=points.at(-1)
  if(points.length<2)return heading+`<div class="sv-empty"><strong>${points.length?(ratio?percent(value(last)):cash(value(last))):'No values yet'}</strong>
    <p>Save values on two different dates to plot performance.</p></div>`
  const values=points.map(value)
  const low=Math.min(...values),high=Math.max(...values)
  const pad=(high-low)*0.1||Math.max(ratio?0.01:100,Math.abs(low)*0.0005)
  const range=high-low+2*pad
  const start=Date.parse(earliest.as_of),span=Date.parse(last.as_of)-start
  const X=x=>Math.round(15+600*(Date.parse(x.as_of)-start)/span)
  const Y=v=>Math.round(12+144*(high+pad-v)/range)
  const line=points.map(x=>X(x)+','+Y(value(x))).join(' ')
  const color=value(last)<value(earliest)?'var(--r)':'var(--a)'
  const label=v=>ratio?n(v,3)+'%':cash(v)
  return heading+`<div class="sv-range"><small>High · ${label(high)}</small><small>Low · ${label(low)}</small></div>
    <svg class="sv-curve" role="img" aria-label="${ratio?'Linked return':'NAV'} from ${label(value(earliest))} on ${day(earliest.as_of)} to ${label(value(last))} on ${day(last.as_of)}" viewBox="0 0 630 176">
     <defs><linearGradient id="sv-area" x1="0" x2="0" y1="0" y2="1"><stop stop-color="${color}" stop-opacity=".26"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
     ${[12,48,84,120,156].map(y=>`<path d="M15 ${y}h600" stroke="var(--border)"/>`).join('')}
     ${low<0&&high>0?`<path d="M15 ${Y(0)}h600" stroke="var(--mute)" stroke-dasharray="5 4"/>`:''}
     <polygon points="15,165 ${line} 615,165" fill="url(#sv-area)"/>
     <polyline points="${line}" stroke="${color}" stroke-width="3" stroke-linejoin="round" fill="none"/>
     ${points.map(x=>`<circle cx="${X(x)}" cy="${Y(value(x))}" r="${x===last?6:points.length<45?4:2}" fill="${color}"><title>${day(x.as_of)} · ${label(value(x))}</title></circle>`).join('')}
    </svg>
    <div class="row"><small>${day(earliest.as_of)}</small><small>${day(last.as_of)}</small></div>
    <small>${n(points.length)} valuations · ${ratio?'Linked period returns exclude external flows.':'NAV includes external cash adjustments.'}</small>`
 }
 function navBridge(r){
  return `<section>${title('NAV calculation',badge(r.complete?'Balanced':'Incomplete',r.complete?'ok':'due'))}
   <div class="ops-spec">
   ${row('Settled cash',cash(r.settled_cash))+row('Sale proceeds due',cash(r.receivable))+row('Purchases payable',cash(-r.payable))}
   ${row('Net cash',cash(r.net_cash))+row('Holdings at market',cash(r.market_value))+row('Dividends receivable',cash(r.dividend_receivable))}
   ${row('Net asset value',cash(r.nav))}
   </div></section>`
 }
 function marks(r,values){
  const held=r.positions.filter(x=>x.qty)
  if(!held.length)return ''
  return `<details class="sv-marks" ${!r.complete||Object.keys(values).length?'open':''}>
   <summary>Review prices · ${n(held.length)} ${held.length===1?'holding':'holdings'}</summary>
   <p>Enter a price in rupees to override the current mark. Leave it blank to use the available quote. Check split and bonus adjustments before saving.</p>
   <form id="sv-marks" autocomplete="off"><div class="ops-fields">${held.map(x=>
    `<label>${esc(x.symbol)} (₹)<input name="${esc(x.symbol)}" value="${amount(values[x.symbol])}" placeholder="${amount(x.mark)||'Enter price'}" inputmode="decimal" maxlength="10"><small>${esc(x.mark_source?.replaceAll('_',' '))}</small></label>`).join('')}</div>
    ${actions(submit('Preview valuation')+button('clear','Clear overrides'))}
   </form></details>`
 }
 function attribution(r){
  const p=r.performance
  if(!p)return '<section><h2>Performance attribution</h2><p>Complete the valuation to unlock performance and attribution.</p></section>'
  const ordered=p.attribution.slice().sort((a,b)=>Math.abs(b.pnl)-Math.abs(a.pnl))
  const peak=Math.max(1,...ordered.map(x=>Math.abs(x.pnl)))
  const bar=x=>`<div class="sv-impact"><div><span style="width:${Math.abs(x.pnl)/peak*50}%;${x.pnl<0?'right:50%;background:var(--r)':'left:50%'}"></span></div>${pnl(x.pnl)}</div>`
  const table=detailTable(['Symbol','Realized Δ','Unrealized Δ','Income Δ','Period P&L','Contribution'],ordered.map(x=>[
   esc(x.symbol),pnl(x.realized),pnl(x.unrealized),pnl(x.income),bar(x),Number.isFinite(x.contribution_pct)?n(x.contribution_pct,4)+' pp':'—'
  ]),'No securities in this period.')
  return `<section>${title('Performance attribution',badge((p.start_date?day(p.start_date):'Opening')+' → '+day(r.as_of)))}
   <div class="sv-receipt">
    <div><small>Price movement</small><strong>${pnl(p.price_pnl)}</strong></div>
    <div><small>Dividend income</small><strong>${pnl(p.income)}</strong></div>
    <div><small>Period P&amp;L</small><strong>${pnl(p.pnl)}</strong></div>
   </div>${table}
   <p><small>Contributions are percentage points of starting NAV. Adjustment entries count as external cash flows at period end.</small></p>
   <div class="sv-equation">${row('Opening NAV',cash(p.start_nav))+row('Net external flow',pnl(p.flow))+row('Period P&L',pnl(p.pnl))+row('Closing NAV',cash(r.nav))}</div></section>`
 }
 function holdings(r){
  return `<section>${title('Holdings & cost basis',badge('Cumulative'))}
   ${detailTable(['Symbol','Delivered','Pending','Net shares','Price','Value','Cost','Realized','Unrealized','Income','Total P&L'],r.positions.map(x=>[
     esc(x.symbol),n(x.delivered_qty),n(x.pending_qty),n(x.qty),cash(x.mark)+'<small>'+esc(x.mark_source.replaceAll('_',' '))+
     (x.mark_at?' · '+time(x.mark_at):'')+'</small>',cash(x.market_value),cash(x.cost),pnl(x.realized),pnl(x.unrealized),cash(x.income),pnl(x.pnl)
   ]),'No securities yet. Submit a paper trade to value a holding.')}
   <p><small>Delivered shares include posted splits and bonuses. Pending shares are net purchases less sales. Income includes dividends paid and accrued.</small></p>
   <div class="sv-equation">${row('Opening capital',cash(r.initial))+row('Adjustments',pnl(r.adjustments))+row('Cumulative P&L',pnl(r.pnl))+row('Net asset value',cash(r.nav))}</div>
   </section>`
 }
 function snapshots(d,active){
  return `<section>${title('Snapshot history',badge('Latest per date'))}
   ${detailTable(['Valuation date','Saved by','Net asset value','Period return','Linked return','Cumulative P&L','Snapshot'],d.history.map(h=>[
    day(h.as_of),esc(h.actor),cash(h.nav),percent(h.performance.return_pct),percent(h.performance.total_return_pct),pnl(h.pnl),
    active?button('snapshot','Open #'+esc(h.id),h.id):'#'+esc(h.id)
   ]),'No snapshots saved yet.')}
   ${active?`<form id="sv-lookup" class="actions"><label>Snapshot ID<input name="id" type="number" min="1" max="2147483647" required placeholder="Earlier version"></label>${submit('Open snapshot')}</form>`:''}</section>`
 }
 function portfolio(d,saved,active,values){
  const r=saved?.report||d.report,p=r.performance
  const period=p?.start_date?'Since '+day(p.start_date):'Since opening'
  const valid=active&&!saved
  const editable=valid&&d.can_save
  const controls=actions((saved?button('current','Current valuation'):'')+button('download','Export JSON')+
    (editable&&r.complete?button('save','Save snapshot','','ops-primary'):''))
  const meta=saved?`Snapshot #${esc(saved.id)} · ${esc(saved.actor)} · ${time(saved.created)} IST`:
    active?'Current preview · '+day(r.as_of):'Illustrative gross valuation'
  return `${banner(d,active,nav(eventsTab,'Corporate actions')+nav(21,'Settlement'))}
   ${metrics(metric('Net asset value',cash(r.nav),day(r.as_of)),metric('Period return',percent(p?.return_pct),period),
     metric('Linked return',percent(p?.total_return_pct),'Since opening'),metric('Max drawdown',percent(p?.max_drawdown_pct),'On linked returns'))}
   <section class="sv-valuation">${title(meta,controls)}
    <small>Gross portfolio value before fees and taxes. Saving a snapshot leaves the paper ledger unchanged.</small>
    ${r.warnings?.length?notice(r.warnings.map(esc).join('<br>')):''}
    ${valid?marks(r,values):''}<div id="sv-save-zone"></div></section>
   <div class="sv-nav-grid"><section id="sv-curve">${trend(d,r,'nav')}</section>${navBridge(r)}</div>
   ${attribution(r)}${holdings(r)}${snapshots(d,active)}`
 }
 // Keep each write's payload and retry key inside the current account tab.
 async function send(path,body,csrf,key){
  let response,result
  try{
   response=await fetch(path,{method:'POST',cache:'no-store',credentials:'same-origin',redirect:'error',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':csrf,'Idempotency-Key':key},
    body:JSON.stringify(body)})
   result=await response.json()
  }catch{throw Error('The local service did not respond. Check the register before retrying.')}
  if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'Check the entered values and refresh.')
  return result
 }
 function start(){
  const page=tab,isEvents=page===eventsTab,el=$('ops-'+page)
  const api='/api/v1/'+(isEvents?'corporate-actions':'nav')
  const active=live()&&accessDesk.can('book')
  let d,current,filter='',pending,suggestions,saved,values={},needsPreview=false
  el.classList.add('cl','sv')
  const find=s=>el.querySelector(s)
  const selected=()=>d.items.find(x=>x.id===current)
  async function run(work){
   if(!el.isConnected||el.dataset.mutating)return
   el.dataset.mutating='true'
   find('[role=alert]')?.replaceChildren()
   try{await work()}catch(e){warn(el,e)}finally{delete el.dataset.mutating}
  }
  function focus(area){
   area.scrollIntoView({block:'nearest'})
   area.querySelector('input,button')?.focus({preventScroll:true})
  }
  function cancel(){
   pending=null
   find('#sv-confirm')?.remove()
  }
  function review(zone,label,details,job){
   cancel()
   pending=job
   zone.insertAdjacentHTML('beforeend',`<div id="sv-confirm" class="ops-review">
    <strong>${esc(label)}</strong>${details}
    ${actions(button('confirm','Confirm','','ops-primary')+button('dismiss','Cancel'))}</div>`)
   focus(find('#sv-confirm'))
  }
  function select(id){
   cancel()
   current=id
   find('#sv-list').innerHTML=register(d,filter,current)
   const area=find('#sv-detail')
   area.innerHTML=detail(d,selected(),active)
   if(id&&window.matchMedia?.('(max-width:960px)').matches)area.scrollIntoView({block:'start'})
  }
  function eventPage(){
   suggestions=active&&d.can_import?intake(d):null
   const links=nav(navTab,'Portfolio NAV')+nav(21,'Settlement')+(d.team?nav(32,'Inbox'):'')+button('export','Export JSON')
   const choices=opt('','All statuses',!filter)+Object.entries(states).map(([k,v])=>opt(k,v,k===filter)).join('')
   return `${banner(d,active,links)}${eventMetrics(d)}
    ${suggestions?.html||''}
    <div class="cl-grid"><section>${title('Event register')}
     <label>Status<select id="sv-filter">${choices}</select></label>
     <div id="sv-list" class="cl-list"></div></section>
     <div id="sv-detail"></div></div>`
  }
  function draw(message=''){
   if(!el.isConnected)return
   pending=null
   needsPreview=false
   el.innerHTML=`<div role="alert"></div>${message?'<div role="status" class="ops-success">'+esc(message)+'</div>':''}`+
    (isEvents?eventPage():portfolio(d,saved,active,values))
   if(isEvents){
    const list=d.items.filter(x=>!filter||x.status===filter)
    const id=list.some(x=>x.id===current)?current:list[0]?.id
    current=id
    find('#sv-list').innerHTML=register(d,filter,id)
    find('#sv-detail').innerHTML=detail(d,selected(),active)
   }
  }
  async function refresh(){
   d=active?await request(api):isEvents?demoEvents():demoNAV()
   saved=null
   values={}
   draw()
  }
  function prefill(index){
   if(!suggestions)return
   const x=suggestions.records[index]
   if(!x)return
   const form=find('#sv-manual'),f=form.elements
   form.reset()
   const type=String(x.type).toUpperCase()
   const kind=Object.keys(kinds).find(k=>type.includes(k))||''
   f.kind.value=kind
   form.querySelector('.sv-terms').innerHTML=termFields(kind)
   f.symbol.value=suggestions.symbol
   f.ex_date.value=x.date
   focus(form)
  }
  async function changeEvent(path,body,reference,key){
   const result=await send(api+path,body,d.csrf,key)
   if(!el.isConnected)return
   d=result
   filter=''
   if(reference)current=d.items.find(x=>x.reference===reference)?.id
   draw(result.message||'Event register updated.')
  }
  function eventSubmit(form){
   const key=crypto.randomUUID(),x=selected()
   if(form.id==='sv-manual'||form.id==='sv-import'){
    if(!d.can_import)return
    const {csv_text,ref}=form.id==='sv-manual'?toCSV(form):{csv_text:form.elements.csv_text.value}
    if(!csv_text.trim()||new TextEncoder().encode(csv_text).byteLength>limit)throw Error('Provide a UTF-8 CSV up to 64 KiB.')
    return review(form,'Register these announcements?',`<pre>${esc(csv_text)}</pre>
     <p>Check the event references, terms and dates. Eligible shares will be calculated from the settlement book. Payments need approval.</p>`,
      ()=>changeEvent('/import',{csv_text},ref,key))
   }
   const action=form.id==='sv-amend'?'amend':form.dataset.operation
   if(!verbs[action]||!x?.actions.includes(action))return
   const fields=new FormData(form)
   const body={version:x.version,note:fields.get('note').trim()}
   let detail=`<p>${esc(x.symbol)} · ${terms(x)} · payment ${day(x.payment_date)}</p>`
   if(action==='amend'){
    body.csv_text=toCSV(form).csv_text
    detail+=`<pre>${esc(body.csv_text)}</pre><p>Review the replacement terms before continuing.</p>`
   }else if(action==='reconcile'){
    body.reported_cash=paise(fields.get('reported_cash'),true)
    body.reported_shares=Number(fields.get('reported_shares'))
    detail+=`<p>Reported ${cash(body.reported_cash)} and ${n(body.reported_shares)} shares. This records evidence without changing the ledger.</p>`
   }else if(action==='approve'||action==='process'){
    detail+=`<p>${action==='approve'?'Authorize the local worker to post when due':'Post now'} · ${benefit(x)} on ${n(x.held)} eligible shares. This affects the simulated settlement book.</p>`
   }
   review(form,verbs[action]+' · '+x.reference+'?',detail+'<p>'+esc(body.note)+'</p>',
    ()=>changeEvent('/'+x.id+'/'+action,body,x.reference,key))
  }
  function navBody(marks){
   const {revision,version,action_version,snapshot_version}=d
   return {today:d.today,revision,version,action_version,snapshot_version,marks}
  }
  async function preview(marks){
   const result=await send(api+'/preview',navBody(marks),d.csrf,crypto.randomUUID())
   if(!el.isConnected)return
   values=marks
   d=result
   draw('Preview updated. No snapshot was saved.')
  }
  async function loadSnapshot(id){
   const result=await request(api+'/snapshots/'+id)
   if(!el.isConnected)return
   saved=result
   draw()
   el.scrollIntoView({block:'start'})
  }
  function navSubmit(form){
   if(form.id==='sv-lookup')return loadSnapshot(Number(form.elements.id.value))
   if(form.id!=='sv-marks'||saved)return
   const marks={}
   for(const [symbol,raw] of new FormData(form)){
    if(!raw.trim())continue
    marks[symbol]=paise(raw)
    if(marks[symbol]>100000000)throw Error('Each price must be ₹10,00,000 or less.')
   }
   return preview(marks)
  }
  function reviewNAV(){
   if(!d.can_save||!d.report.complete||saved)return
   if(needsPreview)throw Error('Preview your edited prices before saving.')
   const key=crypto.randomUUID(),payload=navBody(values)
   const existing=d.history.find(x=>x.as_of===d.report.as_of)
   const changed=existing?`This supersedes snapshot #${esc(existing.id)} for that date. The earlier version stays available by ID.`:'The valuation is recorded for this account.'
   review(find('#sv-save-zone'),'Save NAV of '+cash(d.report.nav)+' for '+day(d.report.as_of)+'?',
    `<p>${changed} No settlement or order is posted.</p>`,async()=>{
     const result=await send(api+'/snapshot',payload,d.csrf,key)
     if(!el.isConnected)return
     d=result
     draw(result.message||'Valuation saved in snapshot history.')
    })
  }
  function eventClick(key,id){
   if(key==='event')return select(Number(id))
   if(key==='export')return save('corporate-actions-'+d.today+'.json',
    JSON.stringify({as_of:d.today,items:d.items},null,2),'application/json')
   if(!active)return
   if(key==='case'&&d.team)return closeDesk.openCase(id)
   if(key==='template'&&d.can_import)return save('corporate-actions.csv',header+'\n','text/csv')
   cancel()
   if(key==='suggest')return prefill(Number(id))
   if(key==='action'&&verbs[id]&&selected()?.actions.includes(id)){
    const area=find('#sv-action')
    area.innerHTML=actionForm(d,selected(),id)
    focus(area)
   }
  }
  function navClick(key,id){
   const report=saved?.report||d.report
   if(key==='curve')return void(find('#sv-curve').innerHTML=trend(d,report,id))
   if(key==='download'){
    const payload={id:saved?.id??null,actor:saved?.actor,created:saved?.created,report}
    return save('portfolio-'+report.as_of+'-'+(saved?.id||'preview')+'.json',JSON.stringify(payload,null,2),'application/json')
   }
   if(!active)return
   if(key==='current'){saved=null;return draw()}
   if(key==='snapshot')return loadSnapshot(Number(id))
   if(key==='clear'&&!saved)return preview({})
   if(key==='save')return reviewNAV()
  }
  el.addEventListener('input',event=>{
   cancel()
   if(event.target.form?.id==='sv-marks')needsPreview=true
  })
  el.addEventListener('change',event=>{
   const input=event.target
   if(input.id==='sv-filter'){
    filter=input.value
    return select(d.items.find(x=>!filter||x.status===filter)?.id)
   }
   if(!active)return
   if(input.name==='kind')input.form.querySelector('.sv-terms').innerHTML=termFields(input.value)
   if(input.type==='file'&&isEvents&&d.can_import){
    cancel()
    run(()=>fileChange(input,limit))
   }
  })
  el.addEventListener('submit',event=>{
   event.preventDefault()
   if(!active)return
   run(()=>{
    cancel()
    return isEvents?eventSubmit(event.target):navSubmit(event.target)
   })
  })
  el.addEventListener('click',event=>{
   const b=event.target.closest('[data-sv]')
   if(!b)return
   event.stopPropagation()
   const {sv:key,id}=b.dataset
   run(()=>{
    if(key==='confirm'&&active)return pending?.()
    if(key==='dismiss'){
     if(pending)return cancel()
     return find('#sv-action')?.replaceChildren()
    }
    if(key==='refresh')return refresh()
    return isEvents?eventClick(key,id):navClick(key,id)
   })
  })
  run(refresh)
 }
 return {view,start}
})()
