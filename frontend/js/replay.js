'use strict'
// One immutable server-side session and a local instruction list. Rewinding
// changes the viewed prefix only. Edits beyond a rewind require an explicit fork.
const replayDesk=(()=>{
 const api='/api/v1/replay',names={manual:'Manual',hold:'Buy and hold',breakout:'Opening range',trend:'3 / 9 trend'}
 const sources={demo:'Fictional',public:'Yahoo · historical',kite:'Kite history',monetry:'Monetry history',csv:'Imported CSV'}
 const live=()=>!window.SNAPSHOT&&document.body.dataset.paperDesk==='true'
 const state={catalog:null,meta:null,plan:null,frame:null,section:'Orders',speed:2,playing:false,vwap:true,
   ticket:{kind:'MARKET',side:'BUY',qty:10,price:''},timer:null,busy:false,info:'',error:'',dirty:false,warning:''}
 const mounted=()=>tab===18&&$('replay-desk')
 const cash=x=>Number.isFinite(x)?money(x/100):'—'
 const pl=x=>Number.isFinite(x)?`<span class="${x<0?'down':x>0?'up':''}">${x<0?'−':x>0?'+':''}${cash(Math.abs(x))}</span>`:'—'
 const clock=(bar,close=true)=>{const m=555+5*(bar-(close?0:1));return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0')}
 const opt=(items,on)=>items.map(([k,label])=>`<option value="${esc(k)}" ${k===on?'selected':''}>${esc(label)}</option>`).join('')
 const button=(title,key,value='',on=false,disabled=false)=>`<button type="button" data-mr="${key}" data-value="${esc(value)}" class="${on?'active':''}" ${disabled?'disabled':''}>${title}</button>`
 const input=(label,key,val,min,max,step=1)=>`<label>${label}<input type="number" name="${key}" value="${esc(val)}" required min="${min}" max="${max}" step="${step}"></label>`
 const later=()=>state.plan.commands.some(c=>c.after>state.plan.cursor)
 function message(){
   const el=$('mr-msg')
   if(el)el.innerHTML=state.warning?`<span>${esc(state.warning)}</span> ${button('Continue','confirm')} ${button('Keep run','dismiss')}`:state.error?`<span class="down">${esc(state.error)}</span>`:esc(state.info)
 }
 function pause(){
   state.playing=false
   clearTimeout(state.timer)
   const b=$('mr-controls')?.querySelector('[data-mr=play]')
   if(b)b.textContent=state.plan?.cursor===75?'↻ Play again':'▶ Play'
 }
 function controls(){
   const {plan:p,speed,playing}=state
   return `<div id="mr-controls" class="row"><div class="actions">
    ${button('↤ Start','seek',1)}${button('−1','step',-1,false,p.cursor===1)}
    ${button(playing?'Ⅱ Pause':p.cursor===75?'↻ Play again':'▶ Play','play','',true)}
    ${button('+1','step',1,false,p.cursor===75)}${button('End ↦','seek',75)}
    <select id="mr-speed" aria-label="Bars per second">${opt([.5,1,2,4,8].map(i=>[i,i+'×']),speed)}</select></div>
    <strong>${clock(p.cursor)} IST <small>· ${p.cursor} / 75</small></strong></div>
    <div class="mr-slider"><small>09:15</small><input id="mr-cursor" type="range" aria-label="Completed bars" min="1" max="75" step="1" value="${p.cursor}"><small>15:30</small></div>`
 }
 function banner(){
   const {meta:m,plan:p}=state
   return `<div class="row mr-bar"><div class="actions"><strong>${esc(m.symbol)}</strong><span>${esc(m.day)}</span>
     <i>${esc(sources[m.source]||m.source)}</i><small>${esc(names[p.model])} · 5 min</small></div>
     ${live()?`<div class="actions">${button('Change session','choose')}${button('Settings','panel','Settings')}${button('Save run','save','',true,later())}</div>`:
       '<small>Offline example · Use PaperDesk.cmd for your own orders and sessions.</small>'}</div>`
 }
 function cards(){
   const s=state.frame.summary
   return tiles([tile('Equity',cash(s.equity),`Started ${cash(state.plan.settings.capital)}`),
     tile('Total P&L',pl(s.pnl),`Realized ${pl(s.realized)}`),
     tile('Available cash',cash(s.available),`${cash(s.reserved)} reserved`),
     tile('Position',n(s.qty,0)+' shares',`Open P&L ${pl(s.unrealized)}`),
     tile('Max drawdown',qPct(s.drawdown_pct),`${cash(s.fees)} fees`)])
 }
 function side(){
   const {plan:p,ticket:t,frame:f}=state, last=f.bars.at(-1),s=f.summary
   const activity=`<div class="mr-log"><h3>Recent activity</h3>${f.events.slice(-3).reverse().map(e=>`<div><small>${clock(e.bar)}</small> ${esc(e.message)}</div>`).join('')||'<p>No actions through this bar.</p>'}</div>`
   const badge=s.halted?notice('Daily loss limit reached. New buys are blocked for the rest of the day.'): ''
   let panel
   if(!live())panel=`<p>Play or step through a fictional three-order script. The chart reveals each candle as it closes.</p>`
   else if(p.model!=='manual')panel=`<p>${esc(names[p.model])} · ${p.quantity} shares. This automatic rule can submit one entry and at most one exit per session.</p>`+button('Choose strategy','panel','Settings')
   else if(later())panel=notice('You rewound past an action. Step forward to replay it or discard the later actions to try a new path.')+button('Discard later actions','fork')
   else if(p.cursor===75)panel=notice('Session closed. Remaining working orders expired. Holdings are marked at the final close.')+button('New simulation','reset')
   else panel=`<form id="mr-ticket">
     <div class="mr-sides">${button('Buy','side','BUY',t.side==='BUY')}${button('Sell','side','SELL',t.side==='SELL')}</div>
     <div class="mr-fields"><label>Type<select name="kind">${opt([['MARKET','Market'],['LIMIT','Limit'],['STOP','Stop']],t.kind)}</select></label>
     ${input('Shares','qty',t.qty,1,100000)}</div>
     ${t.kind==='MARKET'?'':input(t.kind==='STOP'?'Stop trigger ₹':'Limit price ₹','price',t.price,0.01,1000000,.01)}
     <button type="submit" class="active" ${s.halted&&t.side==='BUY'?'disabled':''}>Queue paper ${t.side.toLowerCase()}</button>
     <small>Eligible from ${p.cursor+p.settings.latency<75?clock(p.cursor+1+p.settings.latency,false)+' IST':'after the close'} · ${n(s.available_qty)} shares free to sell</small></form>`
   return box('Replay account',`<div class="row"><strong class="mr-price">${cash(last.close)}</strong><small>Last close · INR</small></div>${badge}${panel}${activity}`)
 }
 function orders(f){
   return table(['ID','After close','Side','Type','Shares','Price','Filled','State','Action / reason'],[...f.orders].reverse().map(o=>[
      '#'+o.id,clock(o.after),esc(o.side),esc(o.kind)+(o.triggered?' · triggered':''),o.qty,cash(o.price),o.filled,esc(o.status),
      live()&&state.plan.model==='manual'&&!later()&&['OPEN','PARTIAL'].includes(o.status)?button('Cancel','cancel',o.id):esc(o.reason||'')]),
      'No orders yet. Orders submitted after a close can first fill on a later bar.')
 }
 function fills(f){
   return table(['Bar open · IST','Order','Side','Shares','Open','Fill','Fee','Value'],f.fills.map(x=>[
      clock(x.bar,false),'#'+x.order_id,esc(x.side),x.qty,cash(x.open),cash(x.price),cash(x.fee),cash(x.price*x.qty)]),'No fills yet.')
 }
 function compare(f,stress){
   const list=stress?f.stress:f.comparison
   return table([stress?'Scenario':'Strategy','P&L',...(stress?['vs baseline']:[]),'Max DD','Fills','Fees','Held','Rejected','Buy lock'],list.map(x=>[
     esc(x.name),pl(x.pnl),...(stress?[pl(x.impact)]:[]),qPct(x.drawdown_pct),x.fills,cash(x.fees),x.qty,x.rejected,x.halted?'Yes':'No']))
 }
 function stressForm(){
   const p=state.plan.stress
   return `<p>Reprice the same order instructions through the current bar. A gap shifts prices from the selected open. A volume cut first affects the following bar. Extra costs and delay apply to the entire run.</p>`+
     (live()?`<form id="mr-stress" class="mr-fields">
       ${input('Start bar','bar',p.bar,1,75)}${input('Gap · %','gap_pct',p.gap_pct,-95,100)}
       ${input('Volume kept · %','volume_pct',p.volume_pct,0,100)}${input('Extra slip · bp','extra_slippage',p.extra_slippage,0,500)}
       ${input('Extra delay · bars','extra_latency',p.extra_latency,0,10)}
       <button type="submit" class="active">Apply stress</button></form>`:
     `<small>Gap ${p.gap_pct}% · keep ${p.volume_pct}% of volume · +${p.extra_slippage} bp slippage · +${p.extra_latency} bars of delay</small>`)
     +`<p>Shock begins at ${clock(p.bar,false)} IST · bar ${p.bar}${state.plan.cursor<p.bar?' · not reached yet':''}. The main chart always shows the baseline. A changed fill can cause a later sell to be rejected.</p>`
 }
 function settings(){
   const {settings:s,model,quantity}=state.plan
   return `<form id="mr-settings"><div class="mr-fields">
    <label>Trading mode<select name="model">${opt(arr(names),model)}</select></label>${input('Rule shares','quantity',quantity,1,100000)}
    ${input('Starting cash ₹','capital',s.capital/100,1000,10000000,.01)}
    ${input('Fee · bp','fee_bps',s.fee_bps,0,500)}${input('Slippage · bp','slippage_bps',s.slippage_bps,0,500)}
    ${input('Extra delay · bars','latency',s.latency,0,10)}${input('Participation · %','participation_bps',s.participation_bps/100,.01,100,.01)}
    ${input('Daily loss · %','loss_bps',s.loss_bps/100,.01,100,.01)}
    </div><p>One basis point (bp) is 0.01%. Fees are charged per fill. The volume budget is shared FIFO and estimated from the prior bar. Limit and stop checks use opening prices only. Stops become market orders once triggered.</p>
    <button class="active" type="submit">Recalculate run</button> ${button('Clear orders and rewind','reset')}</form>`
 }
 function panel(){
   const f=state.frame
   const tabs=['Orders','Fills','Stress tests','Strategies','Events',...(live()?['Settings','Saved runs']:[])]
   const links=tabs.map(k=>button(k==='Orders'?k+' · '+f.orders.length:k==='Fills'?k+' · '+f.fills.length:k,'panel',k,state.section===k)).join('')
   let body
   switch(state.section){
     case 'Fills':body=fills(f);break
     case 'Orders':body=orders(f);break
     case 'Events':body=table(['Bar','Close · IST','Event'],[...f.events].reverse().map(x=>[x.bar,clock(x.bar),esc(x.message)]));break
     case 'Stress tests':body=compare(f,true)+stressForm();break
     case 'Strategies':body=compare(f,false)+`<p>Same session, same execution settings. Rules use ${state.plan.quantity} shares per entry. Each rule tries once. Buy and hold enters after the first bar. Opening range enters above the first six highs and exits below their range midpoint. Trend enters when the 3-bar average exceeds the 9-bar average and exits when that stops.</p>`+(live()?button('Select trading mode','panel','Settings'):'');break
     case 'Settings':body=settings();break
     case 'Saved runs':body=`<p>Last 50 private saves in ${esc(state.catalog.account)}. Reopening checks the saved inputs and recomputes the original result.</p>`+
       table(['Run','Source','Stock','Day','Mode','Bar','Net P&L','Saved · IST',''],state.catalog.archive.map(r=>[
         '#'+r.id,esc(sources[r.origin]),esc(r.symbol),esc(r.day),esc(names[r.model]),r.cursor,pl(r.summary.pnl),dt(r.created),button('Reopen','restore',r.id)]),'No saved runs. Use Save run to archive a session locally.');break
   }
   return `<section id="mr-review"><div class="actions">${links}</div>${body}</section>`
 }
 function choose(){
   const c=state.catalog,m=state.meta
   return box('Open a five-minute session',`<form id="mr-open">
   <div class="mr-fields">
    <label>Source<select name="source">${opt([['demo','Fictional demo'],['feed','Scanner · '+c.account],['csv','Import CSV']],m?.source==='csv'?'csv':m&&m.source!=='demo'?'feed':'demo')}</select></label>
    <label>Stock<select name="symbol">${opt(Object.keys(c.demo).map(s=>[s,s]),m?.symbol)}</select></label>
    <label id="mr-day-label">Trading day<select name="day"></select></label>
    <label id="mr-file-label" hidden>OHLCV file<input type="file" name="upload" accept=".csv,text/csv"></label>
    <button type="submit" class="active">Open session</button>${button('Refresh list','refresh')}${m?button('Back','back'):''}</div>
    <p id="mr-hint"></p><small>75 complete candles · bar starts 09:15–15:25 IST. Imports stay in server memory until closed, evicted or restarted unless you explicitly save the run.</small></form>`)
 }
 function days(){
   const form=$('mr-open')
   if(!form)return
   const fields=form.elements,src=fields.namedItem('source').value,sym=fields.namedItem('symbol').value
   const csv=src==='csv',list=state.catalog[src]?.[sym]||[]
   $('mr-day-label').hidden=csv
   $('mr-file-label').hidden=!csv
   fields.namedItem('upload').required=csv
   fields.namedItem('day').innerHTML=opt(list.map(x=>[x,x]),state.meta?.day)
   form.querySelector('button[type=submit]').disabled=!csv&&!list.length
   $('mr-hint').textContent=csv?'Use examples/replay.example.csv or a private UTF-8 file up to 32 KiB. Header time,open,high,low,close,volume. Prices are rupees.':
    list.length?list.length+' complete weekday sessions available. A new session starts with one completed candle.':
    state.catalog.account==='demo'?'Scanner history is disabled in demo mode. Use CSV or launch paper_api.py --source public.':'No complete days available yet. Wait for the scanner, then refresh this list.'
 }
 function display(){
   if(!mounted())return
   const f=state.frame
   let html=''
   if(state.choosing)html=choose()
   else if(f)html=banner()+cards()+`<div class="mr-split">
    <section><div class="row"><h2>${esc(state.meta.symbol)} · ${cash(f.bars.at(-1).close)}</h2>${button('VWAP','vwap','',state.vwap)}</div>
    ${replayCharts(f.bars,f.fills,f.curve,state.vwap)}${controls()}</section>
    ${side()}</div>`+panel()+`<small>Isolated paper replay · INR · 1× is one five-minute bar per second. Data after the playhead stays hidden. Unfilled orders expire at the close.</small>`
   else if(!live()&&!D.replayExample)html=notice('Launch PaperDesk.cmd and open Market replay for paper simulations, or use the offline Sample.html preview.')
   else html=state.error?button('Reconnect','retry'):'<section>Preparing the replay…</section>'
   $('replay-desk').innerHTML='<div role="status" id="mr-msg"></div>'+html
   if(state.choosing)days()
   message()
 }
 async function request(path,data){
   const opts={cache:'no-store'}
   if(data){
     opts.method='POST'
     opts.headers={'Content-Type':'application/json','X-Edge-CSRF':state.catalog.csrf}
     opts.body=JSON.stringify(data)
   }
   const res=await fetch(api+path,opts)
   const value=await res.json()
   if(!res.ok)throw Error(value.detail||'Replay request failed.')
   return value
 }
 async function loadFrame(meta,plan){
   if(live())return request('/frame',{session:meta.session,...plan})
   const d=D.replayExample,i=plan.cursor
   return {...d.frames[i-1],bars:d.bars.slice(0,i),curve:d.frames.slice(0,i).map(r=>r.point)}
 }
 async function open(body,id,initial=false){
   const old=state.meta
   const meta=id?await request('/restore',{id}):await request('/open',body)
   const plan=meta.plan||{cursor:initial?24:1,commands:[],settings:state.catalog.settings,stress:state.catalog.stress,model:'manual',quantity:10}
   const frame=await loadFrame(meta,plan)
   Object.assign(state,{meta,plan,frame,choosing:false,section:'Orders',dirty:false,
     ticket:{side:'BUY',kind:'MARKET',price:'',qty:10},info:id?'Reopened saved run #'+id+'.':''})
   if(old?.session)request('/close',{session:old.session}).catch(()=>{})
 }
 async function change(patch,dirty=false){
   const plan={...state.plan,...patch}
   const frame=await loadFrame(state.meta,plan)
   state.frame=frame
   state.plan=plan
   if(dirty)state.dirty=true
   if(plan.cursor===75)pause()
 }
 function schedule(){
   clearTimeout(state.timer)
   if(!mounted()||!state.playing||document.hidden)return pause()
   state.timer=setTimeout(()=>perform(async()=>{
      await change({cursor:Math.min(75,state.plan.cursor+1)})
   },true),1000/state.speed)
 }
 async function perform(fn,autoplay=false){
   if(state.busy)return
   if(!autoplay)pause()
   state.busy=true
   state.info=state.error=state.warning=''
   try{await fn()}
   catch(err){
     pause()
     state.error=err.message
     if(mounted()&&err.message&&$('mr-open')&&state.choosing){message();return}
     if(mounted()&&state.frame&&$('mr-msg')){message();return}
   }finally{state.busy=false}
   display()
   if(state.playing)schedule()
 }
 function confirmStep(text,fn){
   state.warning=text
   state.confirm=fn
 }
 async function prepare(){
   if(!mounted())return
   if(state.frame||state.choosing){display();return}
   if(!live()){
     if(D.replayExample){
       const d=D.replayExample
       state.meta=d
       state.plan={cursor:34,model:'manual',commands:[],quantity:10,settings:d.settings,stress:d.stress}
       state.frame=await loadFrame(d,state.plan)
     }
     display()
     return
   }
   await perform(async()=>{
     state.catalog=await request('')
     const day=state.catalog.demo.RELIANCE[0]
     await open({source:'demo',symbol:'RELIANCE',day},null,true)
   })
 }
 function seek(cursor){return change({cursor:Math.max(1,Math.min(cursor,75))})}
 function append(cmd){
   if(later()||state.plan.model!=='manual')throw Error('Rewind edits require discarding later instructions first.')
   if(state.plan.commands.length>=100)throw Error('This run has reached 100 actions.')
   state.section='Orders'
   return change({commands:[...state.plan.commands,{...cmd,after:state.plan.cursor}]},true)
 }
 async function action(k,v){
   const p=state.plan
   if(k==='panel'){
     if(v==='Saved runs')state.catalog=await request('')
     state.section=v
   }
   if(k==='seek')await seek(+v)
   if(k==='step')await seek(p.cursor+(+v))
   if(k==='vwap')state.vwap=!state.vwap
   if(k==='side')state.ticket.side=v
   if(k==='cancel')await append({action:'cancel',order_id:+v})
   if(k==='fork')confirmStep('Remove all later commands in this working copy?',()=>change({commands:p.commands.filter(c=>c.after<=p.cursor)},true))
   if(k==='reset')confirmStep('Clear the working orders and rewind to bar 1?',async()=>{
     await change({cursor:1,commands:[],model:'manual'},true);state.section='Orders'
   })
   if(k==='choose'||k==='refresh'){
     state.catalog=await request('');state.choosing=true
   }
   if(k==='back')state.choosing=false
   if(k==='restore'){
     const restore=()=>open(null,+v)
     if(state.dirty)confirmStep('Replace this unsaved simulation?',restore)
     else await restore()
   }
   if(k==='save')confirmStep('Save all 75 bars, settings and actions in your local database?',async()=>{
     const saved=await request('/save',{session:state.meta.session,...p})
     state.dirty=false
     state.info='Saved locally as run #'+saved.id+'. Reopen it under Saved runs.'
   })
   if(k==='confirm'&&state.confirm){const fn=state.confirm;state.confirm=null;await fn()}
 }
 async function submit(form){
   const data=Object.fromEntries(new FormData(form))
   if(form.id==='mr-open'){
     const {source,symbol,day,upload}=data
     const body={source,symbol}
     if(source==='csv'){
       if(!upload?.size||upload.size>32768)throw Error('Choose a nonempty UTF-8 CSV up to 32 KiB.')
       body.csv_text=new TextDecoder('utf-8',{fatal:true}).decode(await upload.arrayBuffer())
     }else body.day=day
     if(state.dirty)confirmStep('Replace this unsaved simulation with another session?',()=>open(body))
     else await open(body)
     return
   }
   if(form.id==='mr-ticket'){
     const order={action:'order',kind:data.kind,qty:+data.qty,side:state.ticket.side}
     if(data.kind!=='MARKET')order.price=Math.round(+data.price*100)
     await append(order)
     const result=state.frame.orders.at(-1)
     state.info=`Order #${result.id} · ${result.status} ${result.reason||''}`
     return
   }
   const {model,...values}=data
   const params=Object.fromEntries(arr(values).map(([k,v])=>[k,+v]))
   if(form.id==='mr-stress'){await change({stress:params},true);return}
   const {quantity,...settings}=params
   for(const k of ['capital','participation_bps','loss_bps'])settings[k]=Math.round(settings[k]*100)
   const apply=async()=>{
     const commands=model==='manual'?state.plan.commands:[]
     await change({model,quantity,settings,commands},true)
     state.info='Recalculated through bar '+state.plan.cursor+' with the new assumptions.'
     state.section='Strategies'
   }
   if(model!=='manual'&&state.plan.commands.length)confirmStep('Switching to an automatic rule clears the current manual commands. Continue?',apply)
   else await apply()
 }
 document.addEventListener('click',e=>{
   const el=e.target.closest('#replay-desk button[data-mr]')
   if(!el)return
   e.preventDefault();e.stopPropagation()
   const k=el.dataset.mr,v=el.dataset.value
   if(k==='play'&&state.playing){pause();return}
   if(state.busy)return
   if(k==='retry'){prepare();return}
   if(k==='play'){
     perform(async()=>{
       state.playing=true
       if(state.plan.cursor===75)await seek(1)
     },true)
     return
   }
   if(k!=='confirm')state.confirm=null
   perform(()=>action(k,v)).then(()=>{
     if(!mounted())return
     if(state.warning||state.error)$('mr-msg')?.scrollIntoView({block:'nearest'})
     else if(k==='panel'&&v==='Settings')$('mr-review')?.scrollIntoView({block:'nearest'})
   })
 },true)
 document.addEventListener('submit',e=>{
   if(!e.target.closest('#replay-desk'))return
   e.preventDefault()
   perform(()=>submit(e.target)).then(()=>{
     if(state.warning||state.error||state.info)$('mr-msg')?.scrollIntoView({block:'nearest'})
   })
 })
 document.addEventListener('input',e=>{
   const el=e.target
   if(!el.closest('#replay-desk'))return
   pause()
   if(el.closest('#mr-ticket')&&el.name)state.ticket[el.name]=el.value
 })
 document.addEventListener('change',e=>{
   const el=e.target
   if(el.id==='mr-cursor')perform(()=>seek(+el.value))
   if(el.id==='mr-speed')state.speed=+el.value
   if(el.matches('#mr-open select'))days()
   if(el.matches('#mr-ticket select')){
     state.ticket.kind=el.value
     if(!state.ticket.price)state.ticket.price=(state.frame.bars.at(-1).close/100).toFixed(2)
     display()
   }
 })
 document.addEventListener('focusin',e=>{if(e.target.closest('#replay-desk form'))pause()})
 document.addEventListener('visibilitychange',()=>{if(document.hidden)pause()})
 return {view:()=>'<div id="replay-desk"><section>Preparing the replay…</section></div>',start:prepare,pause}
})()
