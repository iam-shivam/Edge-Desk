'use strict'
let D=window.SNAPSHOT||{},sym='RELIANCE',idx='NIFTY',tab=0,cat='All',needle='',busy=false,offline=false
const $=id=>document.getElementById(id), arr=x=>Object.entries(x||{}), esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const n=(x,p=2)=>Number.isFinite(x)?x.toLocaleString('en-IN',{maximumFractionDigits:p,minimumFractionDigits:0}):'—'
const pct=x=>x==null?'—':`<span class="${x<0?'down':'up'}">${x>0?'+':''}${n(x)}%</span>`,money=x=>x==null?'—':'₹'+n(x)
const dt=t=>t?esc(t.slice(0,16).replace('T',' ')):'No timestamp'
const tabs=['Market radar','Price structure','Options flow','Global markets','News & filings','Strategy lab','Paper trades','Trade journal','Analyst notes','Connections','NSE research','Private bots','Algo comparison','Quant lab','Paper desk','Live stream','Derivatives lab','Portfolio risk','Market replay']
tabs.push('Backtesting lab','Experiments','Settlement','Financial audit','Account & access','Approvals','Event monitor','Recovery centre','System health')
tabs.push('Workspaces','API keys','Usage & limits','Daily close','Reconciliation inbox','Trades & charges')
tabs.push('Corporate actions','Portfolio NAV','Market depth')
tabs.push('Exchange recovery','Execution quality')
tabs.push('Algo execution','Execution benchmarks','Smart routing')
tabs.push('Liquidity lab','Trade surveillance','Anomaly lab','Reliability centre','Deployments','Canary releases','Release security')
tabs.push('FIX gateway','Clearing & netting','Margin Centre','Trade lifecycle','Financial history')
const deskRoutes=['paper','stream','derivatives','risk','replay','backtest','experiments','settlement','audit','access','approvals','events','recovery','health','workspaces','keys','usage','daily-close','cases','trades','corporate-actions','nav','depth']
deskRoutes.push('exchange-recovery','execution-quality')
deskRoutes.push('algorithms','execution-benchmark','routing')
deskRoutes.push('liquidity','surveillance','anomalies','resilience','deployments','canary','governance')
deskRoutes.push('fix','clearing','margin','lifecycle','accounting')
function visibleTab(i){
 if(!accessDesk.team())return true
 if(!accessDesk.user()||[6,7,9,11].includes(i))return false
 if([49,50,51,52,53].includes(i))return accessDesk.can('trade')
 if([25,26,27,43,44,45,46,47,48].includes(i))return accessDesk.can('monitor')
 if(i===42)return accessDesk.can('book')
 if([14,15,17,21,22,24,31,32,33,34,35,36,37,38,39,40,41].includes(i))return accessDesk.can('book')
 if([18,19].includes(i))return accessDesk.can('research')
 return true
}
const box=(title,body)=>`<section><h2>${title}</h2>${body}</section>`
const tile=(name,value,detail='')=>`<div class="tile"><small class="cap">${name}</small><div class="big">${value}</div><small>${detail}</small></div>`
const tiles=(x)=>`<div class="tiles">${x.join('')}</div>`
const btn=(label,key,value,on=false)=>`<button data-${key}="${esc(value)}" class="${on?'active':''}">${label}</button>`
const table=(heads,rows,empty='No observations yet.')=>rows.length?`<div class="scroll"><table><thead><tr>${heads.map(x=>`<th>${x}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(x=>`<td>${x??'—'}</td>`).join('')+'</tr>').join('')}</tbody></table></div>`:`<div class="empty">${empty}</div>`
const notice=x=>`<p class="side-note">${x}</p>`,lines=a=>(a||[]).map(x=>`<div class="line">${esc(x)}</div>`).join('')
const report=(data,label='Condition',unit='Mean bp')=>table([label,'Count',unit,'Win %'],arr(data).map(([k,v])=>[esc(k),n(v[0]),n(v[1]),n(v[2])]))
function spark(bars){
 let v=bars.map(x=>x[4]),lo=Math.min(...v),rng=Math.max(...v)-lo||1
 return `<svg class="spark" width="84" height="28" viewBox="0 0 84 28"><polyline points="${v.map((p,i)=>`${i*82/(v.length-1||1)},${25-22*(p-lo)/rng}`).join(' ')}" fill="none" stroke="${v.at(-1)>=v[0]?'#62e5c7':'#ff8393'}" stroke-width="1.5"/></svg>`
}
let horizon='252',model='SMA 20 / 50',vwapOn=true
function go(s){
 if(!/^[A-Z0-9][A-Z0-9&.-]{0,29}$/.test(s))return ''
 return `<a href="https://gocharting.com/terminal?ticker=${encodeURIComponent('NSE:'+s)}" target="_blank" rel="noopener noreferrer" title="Open ${esc(s)} on GoCharting and check the selected symbol">GoCharting ↗</a>`
}
function vwap(a){
 let sum=0,qty=0
 return a.map(([,o,h,l,c,v])=>{
 if(Number.isFinite(v)&&v>0){sum+=v*(h+l+c)/3;qty+=v}
 return qty?sum/qty:null
 })
}
function openAlgoPanel(){
 const q=D.openalgo
 if(!q?.rows?.length)return box('OpenAlgo · '+esc(q?.status||'Off'),'<p>For optional quotes, start your own OpenAlgo instance and run <code>OpenAlgo.cmd</code> on port 8766. Public mode works without it. Broker quotes stay out of saved reports.</p>')
 return box('OpenAlgo · '+esc(q.status),`<small>Received ${dt(q.received)} IST locally. Exchange timestamps unavailable.</small>`+
 table(['Symbol','Last','Bid','Ask','Spread bp','Change','Volume'],q.rows.map(r=>[esc(r.symbol),money(r.ltp),money(r.bid),money(r.ask),r.ask&&r.bid&&r.ask>=r.bid?n(20000*(r.ask-r.bid)/(r.ask+r.bid)):'—',pct(r.change),n(r.volume)]))+
 (q.missing.length?notice('Missing quotes · '+q.missing.map(esc).join(', ')):'')+'<p>Quotes are for comparison only. They cannot trigger orders, paper trades or alerts.</p>')
}
function capitalPlot(a,b,first,last){
 const lines=[[100,...a],[100,...b]]
 const low=Math.min(...lines.flat()),high=Math.max(...lines.flat()),pad=Math.max(1,(high-low)*.06)
 const y=v=>12+195*(high+pad-v)/(high-low+2*pad)
 let marks=''
 for(let j=0;j<=4;j++){
  let p=low-pad+(high-low+2*pad)*j/4
  marks+=`<path d="M8 ${y(p)}h690" stroke="#25364a"/><text x="709" y="${y(p)+4}">${n(p,1)}</text>`
 }
 marks+=`<path d="M8 ${y(100)}h690" stroke="#63788e" stroke-dasharray="3 6"/>`
 for(let k of [1,0])marks+=`<polyline fill="none" stroke="${k?'#efbe72':'#62e5c7'}" stroke-width="2" points="${lines[k].map((v,i)=>`${(8+690*i/a.length).toFixed(2)},${y(v).toFixed(2)}`).join(' ')}"/>`
 return `<div class="chart"><svg viewBox="0 0 785 238" role="img" aria-label="Growth of 100 compared to holding the stock">${marks}<text x="8" y="229">${esc(first)}</text><text x="698" y="229" text-anchor="end">${esc(last)}</text></svg></div>`
}
function comparison(){
 const h=D.histories?.[sym],c=h?.comparison
 if(!c||!Object.keys(c.windows).length)return notice(esc(c?.note||h?.summary||'Waiting for adjusted daily history. Run the public service for this study.'))
 const w=c.windows[horizon]||c.windows['252']
 const chosen=w.models[model],hold=w.models['Buy & hold'],edge=chosen.net-hold.net
 const rules={'SMA 20 / 50':'Hold while the last 20 closes average more than the last 50.',
 '63-day momentum':'Hold when the last close exceeds the close 63 sessions earlier.',
 'Mean reversion':'Enter when price closes more than 1.5 standard deviations below the 20-session mean. Exit when the close reaches that mean.'}
 const head=`<section><div class="row"><h2>${esc(sym)} · adjusted daily prices</h2>${go(sym)}</div>
 <p>${esc(w.first)} to ${esc(w.last)} · ${D.source==='demo'?'Fictional series':'Yahoo Finance'} · ${n(c.cost)} bp assumed round trip</p>
 <div class="row"><div class="actions">${Object.keys(rules).map(k=>btn(k,'model',k,model===k)).join('')}</div><div class="actions">${Object.keys(c.windows).map(k=>btn(k+' sessions','horizon',k,w===c.windows[k])).join('')}</div></div><p>${rules[model]}</p></section>`
 return head+tiles([tile('Net return',pct(chosen.net),n(chosen.count)+' closed trades'),tile('Buy & hold',pct(hold.net),'Same dates and costs'),tile('Max drawdown',n(chosen.dd)+'%','Based on daily closes'),tile('Higher costs',pct(chosen.stress),n(Math.min(9999,c.cost+20))+' bp round trip')])+
 `<div class="cols"><section><div class="row"><h2>Growth of ₹100</h2><small><b>${esc(model)}</b> &nbsp; <span class="amber">Buy & hold</span></small></div>${capitalPlot(chosen.curve,hold.curve,w.first,w.last)}
 <p>${Math.abs(edge)<.005?'Matched buy & hold.':(edge>0?'Ahead of':'Behind')+' buy & hold by '+n(Math.abs(edge))+' percentage points.'} The model held the stock for ${n(chosen.exposure)}% of sessions.</p></section>`+
 box('Moving average sensitivity',`<small>Net returns · fast average down, slow across</small>`+table(['Days',...c.slow],w.grid.map((row,i)=>[c.fast[i],...row.map(v=>pct(v))]))+
 `<p>${w.grid.flat().filter(v=>v>hold.net).length} of 9 settings beat buy & hold. These are historical comparisons. The system does not select a winner for alerts.</p>`)+`</div>`+
 box('Compare on the same dates',table(['Model','Net','Higher cost','Drawdown','Trades','Win %','Exposed %'],arr(w.models).map(([k,m])=>[esc(k),pct(m.net),pct(m.stress),n(m.dd)+'%',m.count,n(m.win),n(m.exposure)]))+
 '<p>Signals use completed closes. Trades fill at the following open with fractional shares, no leverage and no cash interest. All positions close at the end of this test. Costs are split equally between entry and exit. These fixed rules use the same historical sample and have no independent holdout.</p>'+
 btn('See walk-forward tests','tab',5))+
 box(esc(model)+' · simulated trades',table(['Entry','Exit','Adjusted entry','Adjusted exit','Net','Exit fill'],chosen.trades.map(([a,b,o,x,r,how])=>[esc(a),esc(b),money(o),money(x),pct(r),esc(how)])))
}
function chart(d){
 const a=d.series,top=Math.max(...a.map(b=>b[2])),lo=Math.min(...a.map(b=>b[3])),step=700/a.length,y=p=>18+220*(top-p)/(top-lo||1),vol=Math.max(1,...a.map(b=>b[5]))
 let s=''
 for(let j=0;j<5;j++){
 let p=lo+j*(top-lo)/4
 s+=`<path stroke="#233349" d="M0 ${y(p)}h706"/><text x="713" y="${y(p)+4}">${n(p)}</text>`
 }
 for(let p of [d.hi,d.lo])if(p!=null)s+=`<path stroke="#efbe72" stroke-dasharray="5 5" d="M0 ${y(p)}h706"/>`
 a.forEach(([t,o,h,l,c,v],i)=>{
 let x=step*(i+.5),col=c>=o?'#62e5c7':'#fb8191'
 s+=`<g stroke="${col}"><title>${esc(t)} · O ${n(o)} H ${n(h)} L ${n(l)} C ${n(c)} · Vol ${n(v)}</title><path d="M${x} ${y(h)}V${y(l)}"/><path stroke-width="${Math.min(14,step*.66)}" d="M${x} ${y(o)}V${y(c)+(o===c?1:0)}"/><path opacity=".45" stroke-width="${Math.min(14,step*.66)}" d="M${x} 304v-${52*v/vol}"/></g>`
 if(i%Math.ceil(a.length/7)===0)s+=`<text x="${i*step}" y="324">${esc(t)}</text>`
 })
 const vw=vwap(a)
 if(vwapOn&&vw.at(-1)!=null)s+=`<polyline stroke="#87b9ff" fill="none" stroke-width="2" points="${vw.map((v,i)=>v===null?'':((i+.5)*step)+','+y(v)).join(' ')}"/>`
 return `<div class="chart"><svg role="img" aria-label="Intraday candles and volume" viewBox="0 0 787 335">${s}</svg></div><div class="row"><div class="actions">${btn('VWAP '+(vwapOn?'on':'off'),'vwap','1',vwapOn)}<small class="nse-blue">5-minute estimate · ${money(vw.at(-1))}</small></div>${go(sym)}</div><br>`
}
function quote(s){
 return [D.quotes?.[s],D.ticks?.[s],D.indices?.[s]].filter(x=>x?.stamp).sort((a,b)=>Date.parse(b.stamp)-Date.parse(a.stamp))[0]
}
function mark(q){
 if(!q?.stamp)return 'Time unknown'
 const age=Date.now()-Date.parse(q.stamp)
 return `${esc(q.source)} · ${dt(q.stamp)}${!window.SNAPSHOT&&age>=0&&age<60000&&['Kite','Angel One'].includes(q.source)?' · recent':''}`
}
function focusCard(d){
 const q=quote(sym)
 return `<section><div class="row"><div><small class="cap">${esc(sym)} &nbsp; / &nbsp; 5 MIN</small><div class="big">${money(d.price)} &nbsp; ${pct(d.change)}</div></div><i>${esc(d.label)}</i></div>
 <small>Bar closed ${dt(d.stamp)} IST · change from open</small>${chart(d)}
 <div class="row s"><span>High ${n(d.hi)} &nbsp; Low ${n(d.lo)} · prior hour</span><span>${esc(d.trend)} / ${esc(d.vol)} volatility</span></div>
 ${q?`<p>Quote ${money(q.price)} · ${mark(q)}</p>`:''}</section>`
}
function radar(d){
 const rows=arr(D.data),up=rows.filter(([,r])=>r.change>0).length,down=rows.filter(([,r])=>r.change<0).length
 let out=tiles(['NIFTY','BANKNIFTY','SENSEX'].map(s=>{const q=quote(s);return tile(s,n(q?.price)+' '+pct(q?.change),q?mark(q):'Awaiting quote')}))
 if(d){
 out+=`<div class="cols">${focusCard(d)}<section><div class="row"><h2>Watchlist breadth</h2><small>${rows.length} stocks</small></div>
 <div class="progress">${rows.map(([,x])=>`<div style="flex:1;background:${x.change>0?'#62e5c7':x.change<0?'#ff8393':'#708495'}"></div>`).join('')}</div>
 <div class="row"><b>${up} advancing</b><span class="down">${down} declining</span></div><br>
 ${rows.map(([s,x])=>`<div class="line row">${btn(esc(s),'sym',s,s===sym)}${spark(x.series)}${pct(x.change)}</div>`).join('')}</section></div>`
 out+=box('Breakout scanner',table(['Stock','Close','Since open','Volume ×','Efficiency','Regime','Setup','Bar close IST'],rows.map(([s,x])=>[btn(esc(s),'sym',s,s===sym),money(x.price),pct(x.change),n(x.rv),n(x.er),esc(x.trend),x.passed?`<b>${esc(x.label)}</b>`:esc(x.label),dt(x.stamp)])))
 }else out+=notice('Waiting for a continuous session.'+(visibleTab(9)?' Check Connections for feed status.':''))
 if(D.openalgo)out+=openAlgoPanel()
 const b=arr(D.board).length?D.board:Object.fromEntries(arr(D.quotes).filter(([s])=>!['NIFTY','BANKNIFTY','SENSEX'].includes(s)))
 out+=box('Equity tape · F&O underlyings',`<div class="row"><input id="finder" placeholder="Filter symbol" aria-label="Filter symbol" value="${esc(needle)}"><small>${arr(b).length} received · change from previous close</small></div><div id="tape">${tape(b)}</div>`)
 return out
}
function tape(b){
 return table(['Symbol','Price','Day','Source','Time IST'],arr(b).filter(([s])=>s.includes(needle.toUpperCase())).sort((a,b)=>(b[1].change||0)-(a[1].change||0)).map(([s,x])=>[esc(s),money(x.price),pct(x.change),esc(x.source),dt(x.stamp)]),'No matching quotes. Connect Kite or start Monetry to load the wider universe.')
}
function structure(d){
 return focusCard(d)+tiles([tile('Efficiency',n(d.er),'Trend at 0.40 or above'),tile('Relative volume',d.rv==null?'—':n(d.rv)+'×','At least 1.5× to qualify'),tile('Failed breaks',n(d.failures),'Back across level at 30 min')])+
 box('Price structure · latest session',`<p>${esc(d.structure.summary)}</p>`+table(['Time IST','Event','Definition'],d.structure.events.map(r=>[esc(r.time),esc(r.kind),esc(r.detail)])))+
 box('Session comparison',table(['IST','Mean range bp','Mean shares'],arr(d.sessions).map(([s,v])=>[esc(s),n(v[0]),n(v[1])]))+'<p>Open 09:15–11:00 · midday 11:00–14:00 · close 14:00–15:30. Shares traded measure participation. Wick patterns cannot establish intent or order-book liquidity.</p>')+
 box('Aligned peer returns',tiles(arr(d.corr).map(([s,v])=>tile(esc(s),n(v,3))))+'<p>Pearson correlation of up to 75 common intraday returns. At least 30 are required. Strong positive values can flag overlapping exposure.</p>')
}
function options(){
 let x=D.options?.[idx]
 let s=`<div class="actions">${['NIFTY','BANKNIFTY'].map(k=>btn(k,'idx',k,k===idx)).join('')}</div><br>`
 if(!x?.ok)return s+notice(esc(x?.note||'Start Monetry Terminal, connect Angel One, then run Edge Desk. Options require broker access.'))+'<p>Open Sample.html to explore fictional chain data offline.</p>'
 return s+tiles([tile('Underlying',n(x.spot),esc(idx)),tile('Expiry',esc(x.expiry)),tile('Put / call OI',n(x.pcr,3)),tile('Max pain',n(x.maxpain))])+box('Near-the-money strikes',`<small>${esc(x.source)} · received ${dt(x.fetched)}</small><p>${esc(x.note)}</p>`+table(['Call flow','Call IV','Call OI','Δ OI','Call ₹','Strike','Put ₹','Δ OI','Put OI','Put IV','Put flow'],x.rows.map(r=>[esc(r.ce_flow),n(r.ce_iv),n(r.ce_oi),n(r.ce_change),n(r.ce_ltp),`<b>${n(r.strike)}</b>`,n(r.pe_ltp),n(r.pe_change),n(r.pe_oi),n(r.pe_iv),esc(r.pe_flow)])))
}
function globalView(){
 let rows=D.context?.markets||[]
 return tiles(rows.map(x=>tile(esc(x.symbol),n(x.price,4),pct(x.change)+' · '+dt(x.stamp))))+box('Source details',table(['Market','Provider','Ticker / expiry','Currency','Updated IST'],rows.map(x=>[esc(x.symbol),esc(x.source),esc(x.ticker||x.expiry),esc(x.currency),dt(x.stamp)]))+'<p>Public quotes can be delayed and may refer to different sessions. A dash means the provider did not supply a value.</p>')
}
function news(){
 let rows=D.context?.news||[]
 return box('Official releases',`<div class="actions">${['All',...new Set(rows.map(x=>x.category))].map(c=>btn(esc(c),'cat',c,cat===c)).join('')}</div><br>`+rows.filter(x=>cat==='All'||x.category===cat).map(x=>`<div class="line"><div class="row"><small>${esc(x.source)} · ${esc(x.category)}</small><small>${dt(x.stamp)} IST</small></div><p><a rel="noopener noreferrer" target="_blank" href="${esc(x.url)}">${esc(x.title)} ↗</a></p></div>`).join('')+`<p>Up to five items per category. Earnings items are regulatory filings. Coverage is partial.</p>`)
}
function lab(d){
 const h=D.histories?.[sym]
 let out=box('Intraday test · '+esc(sym),`<p>Enter at the first open after a close beyond the prior 12 bars. Exit at the sixth subsequent close. Modelled round trip ${n(D.cost)} bp. ${n(d.skipped)} discontinuous sessions skipped. Overlapping observations are possible.</p>`+
 `<div class="half"><div>${report(d.groups)}</div><div>${report(d.entries,'Entry')}<p>The qualified subset needs efficiency ≥ 0.40 and at least 1.5× same-time median volume across five or more prior days. High volatility means an hourly range ≥ 0.8% of price.</p><p>Confirmation waits for one more directional close. Retests and pullbacks require a touch and directional close at the broken boundary or its midpoint with the signal close within three bars. All fill at the following open, with the same exit time. Missed fills are excluded.</p></div></div>`)
 out=box('Daily strategy comparison',btn('Compare trend, momentum and mean reversion','tab',12))+out
 if(!h?.folds?.length)return out+notice(esc(h?.summary||'Daily history requires a public connection.'))
 return out+box('Daily walk-forward test',`<p>${n(h.count)} adjusted daily bars · ${esc(h.start)} to ${esc(h.end)} · Yahoo Finance</p>`+
 tiles([tile('Test return',pct(h.net),'Compounded'),tile('Buy & hold',pct(h.benchmark)),tile('Max drawdown',n(h.drawdown)+'%'),tile('Wins',n(h.win)+'%',n(h.n)+' trades')])+
 `<p>${esc(h.summary)}</p>`+table(['Test window','Training winner','Trades','Net','Drawdown','Buy & hold'],[...h.folds].reverse().map(f=>[esc(f.period),esc(f.model),n(f.n),pct(f.net),n(f.drawdown)+'%',pct(f.benchmark)]))+
 '<p>The prior 252 sessions select a model for the next 63. Cash can win. The daily model is separate from the five-minute scanner. Selection bias, missing data and simulated fills can materially change results.</p>')
}
function paperView(){
 let p=D.ledger||{}
 return tiles([tile('Realized net',money(p.net)),tile('Closed trades',n(p.closed)),tile('Win rate',p.closed?n(p.win)+'%':'—'),tile('Realized drawdown',money(p.drawdown))])+
 box('Forward paper ledger',`<p>Fresh qualified Kite bars only. Simulate up to ₹10,000 per symbol in whole shares, one position at a time per symbol. Enter at the next open, exit at the sixth bar close, last signal 15:00 IST. Missing data voids the observation. Realized figures exclude open and void trades.</p>`+
 table(['Stock','Signal IST','Side','Status','Qty','Entry','Exit','Fees','Net','Note'],(p.trades||[]).map(x=>[esc(x.symbol),dt(x.stamp),x.side>0?'Long':'Short',esc(x.status),n(x.qty),money(x.entry),money(x.exit),money(x.fees),money(x.pnl),esc(x.reason||'')]),'No simulated fills in this view. Start the Kite worker to record new qualifying signals.'))
}
function journalView(){
 const rows=arr(D.journal)
 if(!rows.length)return box('Import a private trade journal','<p>Copy <code>examples/journal.example.csv</code> to <code>journal.csv</code> in your app folder. Replace all examples with one line per closed trade. Enter the time in IST and include fees in net INR.</p><code>time_ist,setup,net_inr,mistake<br>2026-01-02 10:15,Retest,-120,Early entry</code><p>The running service reads this file at the next scan. Standalone exports exclude journal data.</p>')
 const info=[]
 for(let kind of ['Setup','Hour','Tag']){
 let r=rows.filter(([k,v])=>k.startsWith(kind)&&v[0]>=5)
 if(r.length>1)info.push(`${r[0][0]} had the highest average (${money(r[0][1][1])}). ${r.at(-1)[0]} had the lowest (${money(r.at(-1)[1][1])}).`)
 }
 return box('Closed trades · all symbols',lines(info)+report(D.journal,'Group','Mean ₹')+'<p>Only groups with five or more trades are compared in the notes. Entries in multiple groups overlap.</p>')
}
function notes(){
 return box(esc(D.phase||'Session')+' brief · '+dt(D.generated),lines(D.brief)||'Awaiting the first scan.')+
 box('Local model',D.ai?lines([D.ai])+'<small>Machine-generated. Check all figures against the underlying data.</small>':'<p>The brief above uses deterministic rules. To add a model-generated summary, start the server with <code>--model</code> and an installed local Ollama model. Model output never generates alerts.</p>')+
 box('Observed signals',table(['Symbol','Bar close IST','Price','Setup'],(D.history||[]).map(([s,t,p,l])=>[esc(s),dt(t),n(p),esc(l)]),'No qualified closes recorded by the running service for this source.'))
}
const samples=['/help','5 saal ka RELIANCE trend volume aur split bonus history dikhao','Aaj kin stocks mein sabse bada move ho raha hai aur kyun?','/calls']
const chat={q:'/calls',draft:'',body:'',loading:false}
function botsView(){
 const frozen=!!window.SNAPSHOT||D.source==='demo'
 const ch=(key,title)=>{
 const status=D.bots?.[key]
 return tile(title,status?esc(status.status):'Off',status?`${status.scheduled?(status.subscribed?'Updates on':'Send /subscribe'):'Questions only'} · ${esc(status.latest)}<br>${dt(status.at)} IST`:'Enable in Configure.cmd')
 }
 const text=chat.body||(frozen?D.botExamples?.[chat.q]:'')
 const preview=`<div class="row"><h2>Hinglish preview</h2><i>${frozen?'Saved examples':'Local only'}</i></div>
 <p>Try the same replies you can get in your own chat. This preview cannot send messages or subscribe you.</p>
 <div class="actions">${['Help','RELIANCE · 5Y','Market movers','Daily calls'].map((label,i)=>btn(label,'example',i,chat.q===samples[i])).join('')}</div>
 ${frozen?'':`<form class="actions" id="chat-form" style="margin:16px 0"><input aria-label="Ask the bot" maxlength="260" style="flex:1;min-width:0;max-width:none" id="chat-text" placeholder="INFY ka trend kaisa hai?" value="${esc(chat.draft)}" required><button type="submit">Preview</button></form>`}
 <div style="padding:12px 15px;margin:16px 0 12px auto;border-radius:13px 13px 3px 13px;max-width:85%;background:#1b4041;overflow-wrap:anywhere">${esc(chat.q)}</div>
 <div style="background:#0b1520;border-radius:13px 13px 13px 3px;padding:14px 17px;white-space:pre-line;overflow-wrap:anywhere"><b>Edge Desk</b><br>${esc(chat.loading?'Checking NSE…':text||(frozen?'No example in this file. Run the public service.':'Select a prompt or type a question.'))}</div>`
 return tiles([ch('telegram','Telegram'),ch('whatsapp','WhatsApp')])+
 `<div class="cols"><section>${preview}</section><div>`+
 box('Private automation',`<p>Run <code>Configure.cmd</code> → 1 → Public. Enable a private bot and opt in to scheduled updates. Run <code>Start.cmd</code>, then send <b>/subscribe</b> in that chat.</p>`+
 table(['Weekdays · IST','Report'],[['09:35','Morning movers'],['12:30','Midday movers'],['15:20','Afternoon movers'],['18:15','Daily breakouts']])+
 `<p>Send <b>/status</b> to check or <b>STOP</b> to pause NSE updates. The worker skips stale data. WhatsApp scheduling needs an approved template.</p>`)+
 box('How daily calls work','<p>RELIANCE, INFY, HDFCBANK, ICICIBANK, SBIN and TCS. The daily close must break the previous 20-session high or low with at least 1.5× median volume. Corporate actions and detected gaps can exclude a stock.</p><small>Delayed NSE research · No Kite login or orders</small>')+'</div></div>'
}
async function previewBot(q){
 if(chat.loading||!q.trim())return
 chat.q=q.trim();chat.body='';chat.draft=''
 if(window.SNAPSHOT||D.source==='demo'){render();return}
 chat.loading=true;render()
 try{
 const r=await fetch('/api/bot-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:chat.q})})
 if(!r.ok)throw Error()
 chat.body=(await r.json()).text
 }catch{chat.body='Preview unavailable. Check your connection and try again.'}
 finally{chat.loading=false;if(tab===11)render()}
}
document.addEventListener('input',e=>{if(e.target.id==='chat-text')chat.draft=e.target.value})
document.addEventListener('submit',e=>{if(e.target.id==='chat-form'){e.preventDefault();previewBot(chat.draft)}})
function connections(){
 return tiles([tile('Candle source',esc(D.source)),tile('Kite CLI',D.kiteInstalled?'Detected':'Not found','Presence does not verify login'),tile('Angel One',esc(D.monetry?.state||'Offline'),'via Monetry'),tile('Kite alerts',D.channels?.length?esc(D.channels.join(' + ')):'Off','Separate from NSE bots')])+
 box('NSE messaging','<p>Choose Public in Configure.cmd for Telegram or WhatsApp questions and daily summaries without Kite.</p>'+btn('Open Private bots','tab',11))+
 openAlgoPanel()+box('Worker health',table(['Worker','Last attempt IST','Duration','Result'],arr(D.health).map(([k,v])=>[esc(k),dt(v.stamp),n(v.seconds)+'s',esc(v.status)]))+
 lines([...(D.errors||[]),...(D.context?.errors||[])])+'<p>Historical bars are checked every five minutes during regular hours. Broker quote polling and Angel ticks have independent clocks. Inspect source timestamps, especially on market holidays. Snapshot files capture one run.</p>')+
 box('Connect your accounts','<p>Use <code>KiteLogin.cmd</code> privately. Start <code>Monetry.cmd</code> and connect Angel One in <a href="http://127.0.0.1:8810/terminal.html" target="_blank" rel="noreferrer">Monetry Terminal ↗</a>. Use <code>Configure.cmd</code> to select Kite, configure alerts and optionally enable sign-in startup.</p><p>Stale and duplicate triggers are suppressed. Public, Monetry, and sample candles are ineligible for outbound alerts. No trade placement is implemented.</p>')+
 box('Delivery audit',table(['Channel / event','Status'],(D.alerts||[]).map(r=>r.map(esc)),'No delivery attempts shown. Provider acceptance does not confirm device delivery.'))
}
const nseUI={ticker:'RELIANCE',months:60,question:'',error:'',page:'history',result:null,pending:false}
const nseRanges={1:'1 month',3:'3 months',6:'6 months',12:'1 year',36:'3 years',60:'5 years'}
const nsePrompts=['RELIANCE 5Y trend, volume, splits & bonuses','Aaj sabse bade movers kaun se hain?']
const nsePattern=/^[A-Z0-9][A-Z0-9&.-]{0,29}$/
function nseIntent(raw){
 const input=raw.trim()
 if(!input)throw Error('Enter a question or use the ticker and period below.')
 if(/\b(movers?|gainers?|losers?|biggest moves?|sabse (?:bada|bade|zyada) (?:move|badhe|gire|tez)|top stocks?|market today)\b/i.test(input))
   return {page:'movers'}
 const term=input.match(/\b(\d+)\s*(years?|yrs?|y|saal|sal|months?|mos?|m|mahine|mahina|days?|weeks?|din|hafte)\b/i)
 const months=term?Number(term[1])*(/^(y|s)/i.test(term[2])?12:/^m/i.test(term[2])?1:0):nseUI.months
 if(!Object.hasOwn(nseRanges,months))throw Error('Select 1, 3 or 6 months, or 1, 3 or 5 years.')
 const known=new Set(['RELIANCE','INFY','ICICIBANK','HDFCBANK','SBIN','TCS',...Object.keys(D.board||{}),...Object.keys(D.data||{}),...Object.keys(D.quotes||{}),...(D.nse?.movers?.rows||[]).map(r=>r.symbol)])
 const words=input.replace(term?.[0]||'',' ').replace(/\bNSE:/ig,' ').replace(/\bInfosys\b/ig,'INFY').replace(/\b(HDFC|ICICI)\s+Bank\b/ig,'$1BANK').replace(/\bSBI\b/ig,'SBIN').replace(/\bReliance Industries\b/ig,'RELIANCE').trim().split(/[\s,()?!/]+/).map(w=>w.replace(/\.$/,'')).filter(Boolean)
 const reserved=/^(NSE|EQ|EOD|OHLC|SMA|DMA|MCP|SHOW|ME|THE|TELL|WHAT|OR|AND|WITH|OF|FOR|IN|LAST|PRICE|TREND|VOLUME|SPLIT[S]?|BONUS(?:ES)?|HISTORY|DIVIDENDS?|CHECK|STOCK|CLOSE|AUR|KA|KI|KE|DIKHAO|DATA|PLEASE|RAW|CHANGE|CORPORATE|ACTIONS?)$/
 const symbols=new Set(words.filter(w=>!reserved.test(w.toUpperCase())&&(known.has(w.toUpperCase())||nsePattern.test(w)||words.length===1)).map(w=>w.toUpperCase()))
 if(symbols.size!==1||!nsePattern.test([...symbols][0]))throw Error('Ask about one NSE ticker in capitals, such as INFY, or ask for today’s movers.')
 return {page:'history',ticker:[...symbols][0],months}
}
function nseSlice(x,months){
 const to=x?.bars?.at(-1)?.[0]
 if(!to||months===60)return x
 const [year,month,day]=to.split('-').map(Number)
 const lastDay=new Date(Date.UTC(year,month-months,0)).getUTCDate()
 const from=new Date(Date.UTC(year,month-1-months,Math.min(day,lastDay))).toISOString().slice(0,10)
 return {...x,start:from,end:to,bars:x.bars.filter(b=>b[0]>=from),actions:(x.actions||[]).filter(a=>a.date>=from&&a.date<=to)}
}
async function askNSE(mode){
 if(nseUI.pending)return
 const state=nseUI
 state.error=''
 try{
   if(mode==='ask')Object.assign(state,nseIntent(state.question))
   else state.page=mode
   if(state.page==='movers')return
   state.ticker=state.ticker.trim().toUpperCase()
   if(!nsePattern.test(state.ticker))throw Error('Use a ticker like RELIANCE or M&M.')
   if(window.SNAPSHOT||D.source==='demo'){
     const stored=D.nse?.research
     if(!stored?.bars?.length||stored.symbol!==state.ticker)throw Error('Only the bundled history is available here. Use Start.cmd in public mode to look up another ticker.')
     state.result=nseSlice(stored,state.months)
     return
   }
   state.pending=true
   if(tab===10)render()
   const r=await fetch('/api/nse?'+new URLSearchParams({symbol:state.ticker,months:state.months}),{cache:'no-store'})
   const result=await r.json().catch(()=>null)
   if(!r.ok||!result||result.symbol!==state.ticker)throw Error(result?.error||'The exchange request failed. Check the ticker and try again.')
   state.result=result
 }catch(e){
   state.error=e instanceof TypeError?'The local service is unreachable. Check the server and retry.':e.message
 }finally{
   state.pending=false
   if(tab===10)render()
 }
}
function nseChart(bars,actions){
 const closes=bars.map(b=>b[4]),low=Math.min(...closes),high=Math.max(...closes),range=high-low||1
 const maxVolume=Math.max(1,...bars.map(x=>x[5]||0))
 const px=i=>8+i*706/Math.max(1,bars.length-1),py=c=>18+180*(high-c)/range
 let marks=''
 for(let i=0;i<4;i++){
   const price=low+(high-low)*i/3
   if(high===low&&i)continue
   marks+=`<path stroke="#26384c" d="M8 ${py(price)}h706"/><text x="721" y="${py(price)+4}">${n(price)}</text>`
 }
 marks+=`<path d="M${closes.map((c,i)=>px(i).toFixed(2)+' '+py(c).toFixed(2)).join('L')}" stroke="#62e5c7" fill="none" stroke-width="1.7"/>`
 const dates=new Set(actions.filter(a=>/bonus|split|sub.division/i.test(a.type+' '+a.detail)).map(a=>a.date))
 bars.forEach(([day,o,h,l,c,v],i)=>{
   const x=px(i),w=Math.min(14,706/bars.length)
   if(dates.has(day))marks+=`<path d="M${x} 8V270" stroke="#efbe72" stroke-dasharray="3 4"/><circle fill="#efbe72" cx="${x}" cy="${py(c)}" r="4"/>`
   if(v>0)marks+=`<path d="M${x} 270v-${(v*55/maxVolume).toFixed(2)}" stroke="#649ddc" stroke-width="${w*.85}"/>`
   marks+=`<rect x="${x-w/2}" y="5" width="${w}" height="268" fill="transparent"><title>${esc(day)} · Open ${money(o)} · High ${money(h)} · Low ${money(l)} · Close ${money(c)} · ${n(v)} shares</title></rect>`
   if(i%Math.ceil(bars.length/5)===0)marks+=`<text x="${x}" y="291">${esc(day)}</text>`
 })
 return `<div class="chart"><svg role="img" aria-label="Unadjusted NSE closing prices in rupees with daily volume below" viewBox="0 0 798 300">${marks}</svg></div><small><b>Raw close</b> · <span class="nse-blue">Shares traded</span> · <span class="amber">Matched split or bonus dates</span></small>`
}
function nseHistory(x){
 if(!x)return notice('Choose a ticker and period above to load daily history.')
 const bars=(x.bars||[]).filter(b=>Number.isFinite(b?.[4])&&b[4]>0)
 const actions=x.actions||[]
 const gaps=(x.excluded||[]).filter(day=>day>=x.start&&day<=x.end)
 const errors=lines(x.errors)+(gaps.length?notice('NSE returned only non-EQ records on '+n(gaps.length)+' dates. Excluded from the chart and averages · '+gaps.slice(0,6).map(esc).join(', ')+(gaps.length>6?'…':'')):'')
 const source=`<div class="row"><small>nse-bhavcopy · ${esc(x.symbol)} · ${dt(x.start)} to ${dt(x.end)}</small>${go(x.symbol)}</div>`
 let out=''
 if(bars.length){
   const first=bars[0],last=bars.at(-1),volumes=bars.slice(-21,-1).map(b=>b[5]).filter(Number.isFinite)
   const avg=volumes.reduce((s,v)=>s+v,0)/(volumes.length||1)
   const ratio=avg>0&&Number.isFinite(last[5])?last[5]/avg:null
   const last50=bars.slice(-50),mean=last50.reduce((s,b)=>s+b[4],0)/last50.length
   out+=tiles([tile(esc(x.symbol)+' · close',money(last[4]),dt(last[0])),tile('Price trend',bars.length<50?'—':last[4]===mean?'At average':last[4]>mean?'Above average':'Below average',bars.length<50?'Needs 50 closes':'50-close average '+money(mean)),tile('Latest volume',n(last[5],0),'Shares'),tile('Relative volume',ratio==null?'—':n(ratio)+'×',`vs ${volumes.length} prior sessions`)])
   out+=box('Daily prices & volume',source+`<p>${n(bars.length)} sessions received · ${dt(first[0])} to ${dt(last[0])}</p>`+
    notice('Prices are unadjusted. Splits and bonus issues can create mechanical price drops and distort moving averages. Review the action dates below before comparing periods.')+
    errors+nseChart(bars,actions)+`<p>${esc(x.note||'')}</p>`+
    table(['Date','Open','High','Low','Close','Shares'],bars.slice(-5).reverse().map(b=>[esc(b[0]),...b.slice(1,6).map(v=>n(v))])))
 }else out+=box('Daily history',source+notice('No usable daily prices were returned.')+errors+lines([x.note||'Check the ticker or try again later.']))
 return out+box('Corporate actions',table(['Date','Action','Details'],actions.map(a=>[esc(a.date),esc(a.type),esc(a.detail)]),'No action records returned for this range. Coverage may be incomplete.'))
}
function nseMovers(){
 const x=D.nse?.movers||{}
 const rows=(x.rows||[]).filter(r=>r.symbol&&Number.isFinite(r.change)).sort((a,b)=>Math.abs(b.change)-Math.abs(a.change))
 const matches=[]
 for(const r of rows){
   const name=r.symbol.toUpperCase()
   if(name.length<3)continue
   const article=(D.context?.news||[]).find(a=>a.source==='NSE'&&a.title.toUpperCase().split(/[^A-Z0-9&.-]+/).includes(name)&&/^https:\/\//i.test(a.url))
   if(article)matches.push(`<div class="line"><b>${esc(name)}</b> · ${dt(article.stamp)} IST<br><a href="${esc(article.url)}" target="_blank" rel="noopener noreferrer">${esc(article.title)} ↗</a></div>`)
 }
 return box('Largest moves in the returned list',`<small>cm-market · delayed · ${dt(x.stamp)} IST</small><p>${esc(x.note||'')}</p>`+
   table(['Symbol','Price','Day','Shares'],rows.map(r=>[btn(esc(r.symbol),'research',r.symbol),money(r.price),pct(r.change),n(r.volume)]),'No movers available yet.'+(visibleTab(9)?' Check Connections.':'')))+
   box('What could explain a move?',`<p>These price changes alone cannot establish a cause. Compare the timing with filings, sector moves and the wider market. Headline matches use exact ticker text in recent NSE releases.</p>`+(matches.join('')||'<small>No matching ticker in the loaded NSE headlines.</small>'))
}
function nseView(){
 const u=nseUI
 const options=Object.entries(nseRanges).map(([k,v])=>`<option value="${k}" ${+k===u.months?'selected':''}>${v}</option>`).join('')
 const pending=u.pending?'disabled':''
 const panel=`<section class="nse"><div class="row"><h2>Ask NSE</h2><a href="https://www.nseindia.in/nse-mcp" target="_blank" rel="noopener noreferrer">Official NSE MCP ↗</a></div>
 <p>Ask about one ticker’s trend, volume and corporate actions, or the biggest movers. Local rules read English and Hinglish prompts.</p>
 <form id="nse-query" class="actions"><input id="nse-q" value="${esc(u.question)}" maxlength="180" placeholder="5 saal ka RELIANCE trend aur volume dikhao" aria-label="Ask NSE" ${pending}><button type="submit" class="active" ${pending}>Ask</button></form>
 <div class="actions nse-prompts">${nsePrompts.map((p,i)=>btn(esc(p),'prompt',i)).join('')}</div>
 <form id="nse-search" class="actions"><input id="nse-symbol" value="${esc(u.ticker)}" maxlength="30" aria-label="NSE symbol" placeholder="NSE ticker" ${pending}><select aria-label="History period" id="nse-range" ${pending}>${options}</select><button type="submit" class="${u.page==='history'?'active':''}" ${pending}>Load history</button><button type="button" data-movers="1" class="${u.page==='movers'?'active':''}" ${pending}>Movers</button></form>
 <p class="s">${window.SNAPSHOT?'Saved report · Only the included data can be explored.':D.source==='demo'?'Demo · New NSE requests are disabled.':'Personal research · Delayed cash-market snapshots and raw daily data. Only the symbol and period are sent to the local backend.'}</p>
 <div aria-live="polite">${u.error?notice(esc(u.error)):''}${lines(D.nse?.errors)}</div></section>`
 return panel+(u.pending?notice('Loading exchange records for '+esc(u.ticker)+'… A five-year request may take 90 seconds.'):u.error?'':u.page==='movers'?nseMovers():nseHistory(u.result||D.nse?.research))
}
document.addEventListener('submit',e=>{
 if(e.target.id!=='nse-search'&&e.target.id!=='nse-query')return
 e.preventDefault()
 askNSE(e.target.id==='nse-search'?'history':'ask')
})
document.addEventListener('input',e=>{
 if(e.target.id==='nse-q')nseUI.question=e.target.value
 if(e.target.id==='nse-symbol')nseUI.ticker=e.target.value
})
document.addEventListener('change',e=>{if(e.target.id==='nse-range')nseUI.months=Number(e.target.value)})
let lastNavTab=-1
function render(){
 if(accessDesk.team()&&!accessDesk.user())return
 if(!visibleTab(tab))tab=0
 if(tab!==36)depthDesk.stop()
 if(tab!==37&&tab!==38)executionDesk.stop()
 if(tab!==39&&tab!==40)algorithmDesk.stop()
 if(tab!==41)routingDesk.stop()
 if(tab!==42&&tab!==43)intelligenceDesk.stop()
 if(tab!==44)anomalyDesk.stop()
 const rows=tab===12&&arr(D.histories).length?arr(D.histories):arr(D.data)
 if(rows.length&&!rows.some(([s])=>s===sym))sym=rows[0][0]
 const d=D.data?.[sym]
 $('clock').innerHTML=`<i>${D.source==='demo'?'SIMULATION':window.SNAPSHOT?'SAVED SNAPSHOT':offline?'DISCONNECTED':'LOCAL WORKER'}</i>${esc(({kite:'Kite candles',monetry:'Monetry / Yahoo · delayed',public:'Public · may be delayed',demo:'Fictional data'})[D.source]||'Starting')} <small>Scan ${dt(D.generated)} IST</small>`
 $('clock').insertAdjacentHTML('beforeend',platformDesk.header()+accessDesk.header())
 if(tab!==lastNavTab){
  const nav=$('nav')
  nav.innerHTML=tabs.map((t,i)=>visibleTab(i)?btn(`<span>${String(i+1).padStart(2,'0')}</span>${t}`,'tab',i,i===tab):'').join('')
  const active=nav.querySelector('[data-tab="'+tab+'"]')
  if(active&&nav.scrollWidth>nav.clientWidth)nav.scrollLeft=active.offsetLeft-nav.offsetLeft-(nav.clientWidth-active.offsetWidth)/2
  if(active&&nav.scrollHeight>nav.clientHeight){
   const y=active.getBoundingClientRect().top-nav.getBoundingClientRect().top
   if(y<0||y+active.offsetHeight>nav.clientHeight)nav.scrollTop+=y-(nav.clientHeight-active.offsetHeight)/2
  }
  lastNavTab=tab
 }
 $('head').innerHTML=`<div class="row"><h1>${tabs[tab]}</h1>${[0,1,5,12].includes(tab)&&rows.length?`<select id="stock" aria-label="Active stock">${rows.map(([s])=>`<option ${s===sym?'selected':''}>${esc(s)}</option>`).join('')}</select>`:''}</div>`
 $('issues').textContent=offline?'Worker unreachable. The display is frozen.':D.errors?.length?D.errors.length+' scan issues'+(visibleTab(9)?' · see Connections':' · check feed status with your administrator'):!window.SNAPSHOT&&D.source!=='demo'&&D.generated&&Date.now()-Date.parse(D.generated)>360000?'Last scan is older than six minutes. Check timestamps.':''
 let positions=[...document.querySelectorAll('.scroll,.chart')].map(x=>[x.scrollTop,x.scrollLeft])
 if(tab===15&&$('stream-desk')){streamActive(true);return}
 if(tab===16&&$('derivatives-lab')&&derivativesCurrent())return
 if(tab===17&&$('risk-desk')){riskDesk.refresh();return}
 if(tab===18&&$('replay-desk'))return
 if(tab>=19&&$('ops-'+tab))return
 if(tab!==18)replayDesk.pause()
 let fn=[radar,structure,options,globalView,news,lab,paperView,journalView,notes,connections,nseView,botsView,comparison,quantView,tradingView,streamView,derivativesView,riskDesk.view,replayDesk.view,
  studyDesk.view,studyDesk.view,settlementDesk.view,settlementDesk.view,accessDesk.view,accessDesk.view,
  reliabilityDesk.view,reliabilityDesk.view,reliabilityDesk.view,
  platformDesk.view,platformDesk.view,platformDesk.view,
  closeDesk.view,closeDesk.view,tradeDesk.view,servicingDesk.view,servicingDesk.view,depthDesk.view,
  executionDesk.view,executionDesk.view,algorithmDesk.view,algorithmDesk.view,routingDesk.view,
  intelligenceDesk.view,intelligenceDesk.view,anomalyDesk.view,resilienceDesk.view,deploymentDesk.view,canaryDesk.view,governanceDesk.view,fixDesk.view,clearingDesk.view,marginDesk.view,lifecycleDesk.view,financialDesk.view][tab]
 $('area').innerHTML=!d&&[1,5].includes(tab)?notice('No five-minute bars available.'+(visibleTab(9)?' Check Connections.':'')):fn(d)
 streamActive(tab===15)
 if(tab===17)riskDesk.refresh()
 if(tab===18)replayDesk.start()
 if(tab===19||tab===20)studyDesk.start()
 if(tab===21||tab===22)settlementDesk.start()
 if(tab===23||tab===24)accessDesk.start()
 if(tab>=25&&tab<=27)reliabilityDesk.start()
 if(tab>=28&&tab<=30)platformDesk.start()
 if(tab===31||tab===32)closeDesk.start()
 if(tab===33)tradeDesk.start()
 if(tab===34||tab===35)servicingDesk.start()
 if(tab===36)depthDesk.start()
 if(tab===37||tab===38)executionDesk.start()
 if(tab===39||tab===40)algorithmDesk.start()
 if(tab===41)routingDesk.start()
 if(tab===42||tab===43)intelligenceDesk.start()
 if(tab===44)anomalyDesk.start()
 if(tab===45)resilienceDesk.start()
 if(tab===46)deploymentDesk.start()
 if(tab===47)canaryDesk.start()
 if(tab===48)governanceDesk.start()
 if(tab===49)fixDesk.start()
 if(tab===50)clearingDesk.start()
 if(tab===51)marginDesk.start()
 if(tab===52)lifecycleDesk.start()
 if(tab===53)financialDesk.start()
 document.querySelectorAll('.scroll,.chart').forEach((x,i)=>{if(positions[i]){x.scrollTop=positions[i][0];x.scrollLeft=positions[i][1]}})
}
document.addEventListener('click',e=>{
 if(accessDesk.team()&&!accessDesk.user())return
 const b=e.target.closest('button')
 if(!b)return
 if(b.type==='submit'&&b.form)return
 if(b.dataset.example!=null)return previewBot(samples[+b.dataset.example])
 if(b.dataset.prompt!=null){
   if(!nseUI.pending)nseUI.question=nsePrompts[+b.dataset.prompt]
   return askNSE('ask')
 }
 if(b.dataset.movers)return askNSE('movers')
 if(b.dataset.research){
   nseUI.ticker=b.dataset.research
   return askNSE('history')
 }
 if(b.dataset.tab!=null){
  if(!visibleTab(+b.dataset.tab))return
  tab=+b.dataset.tab
  if(document.body.dataset.paperDesk&&!window.SNAPSHOT)history.replaceState(null,'',location.pathname+location.search+(deskRoutes[tab-14]?'#'+deskRoutes[tab-14]:''))
  window.scrollTo(0,0);$('area').innerHTML=''
 }
 if(b.dataset.sym)sym=b.dataset.sym
 if(b.dataset.idx)idx=b.dataset.idx
 if(b.dataset.cat)cat=b.dataset.cat
 if(b.dataset.horizon)horizon=b.dataset.horizon
 if(b.dataset.model)model=b.dataset.model
 if(b.dataset.vwap)vwapOn=!vwapOn
 if(b.dataset.qview)quantUI.view=b.dataset.qview
 if(b.dataset.qpair)quantUI.pair=b.dataset.qpair
 if(b.dataset.qmodel)quantUI.model=b.dataset.qmodel
 if(b.dataset.qperiod)quantUI.period=b.dataset.qperiod
 render()
 if(tab===14&&visibleTab(14))tradingRefresh()
 if(b.dataset.qpair)document.querySelector('#q-focus')?.scrollIntoView({block:'start'})
})
document.addEventListener('change',e=>{if(e.target.id==='stock'){sym=e.target.value;render()}})
document.addEventListener('input',e=>{if(e.target.id==='finder'){
 needle=e.target.value
 $('tape').innerHTML=tape(arr(D.board).length?D.board:Object.fromEntries(arr(D.quotes).filter(([s])=>!['NIFTY','BANKNIFTY','SENSEX'].includes(s))))
}})
async function refresh(){
 if(busy)return
 busy=true
 try{
 const r=await fetch('/api/state',{cache:'no-store'})
 if(!r.ok)throw Error()
 D=await r.json();offline=false
 }catch{offline=true}
 busy=false
 if(!['INPUT','SELECT'].includes(document.activeElement?.tagName)||(offline&&tab!==10))render()
 if(tab===14&&visibleTab(14))tradingRefresh()
}
const route=deskRoutes.indexOf(location.hash.slice(1))
if(window.SNAPSHOT){
 if(D.nse?.research)tab=10;if(D.botExamples)tab=11;if(D.histories?.RELIANCE?.comparison)tab=12;if(D.quant?.pairStudy)tab=13
 if(D.paperExample)tab=14;if(D.streamExample)tab=15;if(D.derivativeExamples)tab=16;if(D.riskExamples)tab=17;if(D.replayExample)tab=18
 if(D.studyExample)tab=20
 if(route>=0)tab=14+route
 render()
}else{
 if(document.body.dataset.paperDesk)tab=14
 if(route>=0)tab=14+route
 const launchDesk=()=>{refresh();setInterval(refresh,4000)}
 if(accessDesk.team())accessDesk.init().then(ready=>{if(ready)launchDesk()})
 else launchDesk()
}
