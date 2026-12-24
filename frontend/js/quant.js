'use strict'
// Shared controls for live refresh and self-contained HTML exports.
const quantUI={view:'Pairs',pair:'',model:'Minimum variance',period:'63',capital:100000}
const qPct=(value,digits=2)=>Number.isFinite(value)?n(value,digits)+'%':'—'
const qKey=p=>p.a+' / '+p.b
function qControl(list,active,key){
 return `<div class="actions q-switch">${list.map(v=>btn(esc(v),key,v,active===v)).join('')}</div>`
}
function qPlot({series,labels,marks=[],band=false,events=[],title}){
 const values=series.flatMap(s=>s.data).filter(Number.isFinite).concat(marks)
 if(!values.length||!series[0].data.some(Number.isFinite))return notice('No valid series for this period.')
 const low=Math.min(...values),high=Math.max(...values),pad=Math.max(.1,(high-low)*.09)
 const x=i=>+(12+600*i/(series[0].data.length-1||1)).toFixed(2)
 const y=v=>+(14+192*(high+pad-v)/(high-low+pad*2)).toFixed(2)
 const points=a=>a.map((v,i)=>`${x(i)},${y(v)}`)
 let svg=''
 for(let i=0;i<5;i++){
  const v=low-pad+(high-low+pad*2)*i/4
  svg+=`<path d="M12 ${y(v)}H612" stroke="#243246"/><text x="621" y="${y(v)+4}">${n(v,1)}</text>`
 }
 for(let v of marks)svg+=`<path d="M12 ${y(v)}H612" stroke="${v===0||v===100?'#7390aa':'#f0c477'}" stroke-dasharray="5 5" opacity=".85"><title>${n(v)}</title></path>`
 if(band)svg+=`<polygon points="${points(series[0].data).concat(points(series[1].data).reverse()).join(' ')}" fill="#66a8ff" fill-opacity=".18"/>`
 for(const s of series)svg+=`<polyline fill="none" points="${points(s.data).join(' ')}" stroke="${s.color}" stroke-width="${s.thin?1:2.2}" stroke-linejoin="round"/>`
 for(const e of events)if(e.index>=0)svg+=`<circle cx="${x(e.index)}" cy="${y(series[0].data[e.index])}" r="4" stroke="#111b29" fill="${e.color}"><title>${esc(e.label)}</title></circle>`
 return `<div class="chart q-chart"><svg viewBox="0 0 685 235" role="img" aria-label="${esc(title)}">${svg}<text x="12" y="228">${esc(labels[0])}</text><text x="612" y="228" text-anchor="end">${esc(labels[1])}</text></svg></div>`
}
function qBars(r){
 const peak=Math.max(...r.histogram.map(b=>b[2])),width=600/r.histogram.length
 const bars=r.histogram.map(([lo,hi,count],i)=>{
  const px=count*152/peak
  return `<rect x="${12+i*width}" y="${189-px}" width="${width-3}" height="${px}" rx="3" fill="${hi<=0?'#ed8194':lo>=0?'#56cbb3':'#9aadc3'}"><title>${qPct(lo)} to ${qPct(hi)} · ${count} paths</title></rect><text x="${12+(i+.5)*width}" y="${182-px}" text-anchor="middle">${count}</text>`
 }).join('')
 return `<div class="chart q-chart"><svg viewBox="0 0 625 225" role="img" aria-label="Number of paths by terminal return">${bars}<path d="M12 190H612" stroke="#55718a"/><text x="12" y="215">${qPct(r.histogram[0][0],1)}</text><text x="312" y="215" text-anchor="middle">Terminal return</text><text x="612" y="215" text-anchor="end">${qPct(r.histogram.at(-1)[1],1)}</text></svg></div>`
}
function qRange(p){
 return `<p class="s">Training ${dt(p.train_start)} – ${dt(p.train_end)} &nbsp; · &nbsp; Evaluation ${dt(p.test_start)} – ${dt(p.test_end)}</p>`
}

function qPairs(study,detail){
 if(!study?.pairs?.length)return notice(esc(study?.note||'The aligned sample is unavailable.'))
 const sorted=[...study.pairs].sort((a,b)=>Number(b.eligible)-Number(a.eligible)||(a.pvalue??2)-(b.pvalue??2))
 const eligible=sorted.filter(p=>p.eligible)
 const p=sorted.find(s=>qKey(s)===quantUI.pair)||sorted.find(s=>s.simulated)||sorted[0]
 const picker=`<select id="q-picker" aria-label="Select a pair">${sorted.map(s=>`<option ${s===p?'selected':''}>${esc(qKey(s))}</option>`).join('')}</select>`
 const tag=p=>p.eligible?'<span class="up">Passed screen</span>':'<span class="amber">Excluded</span>'
 const title=`<div class="row" id="q-focus"><h2>${detail?'Statistical arbitrage · trade replay':'Spread diagnostics'}</h2>${picker}</div>`
 const heading=`${title}${qRange(study)}<div class="row"><h3>${tag(p)} &nbsp; ${esc(p.reason)}</h3>${p.beta==null?'':`<small>log ${esc(p.a)} − (${n(p.intercept,4)} ${p.beta<0?'−':'+'} ${n(Math.abs(p.beta),4)} × log ${esc(p.b)})</small>`}</div>`
 const series=p.spread_z,days=study.test_dates,labels=[study.test_start,study.test_end]
 const marks=p.trades.flatMap(t=>[{index:days.indexOf(t.entry),color:'#62e5c7',label:'Entry · '+t.entry},{index:days.indexOf(t.exit),color:'#ff8393',label:'Exit · '+t.exit}])
 const spread=qPlot({series:[{data:series,color:'#91bcfa'}],labels,marks:[-2,0,2],events:detail?marks:[],title:'Holdout spread z-score with reference lines at minus two, zero and two'})
 if(!detail){
  const head=tiles([tile('PAIRS TESTED',study.family,'One fixed direction per pair'),tile('PASSED SCREEN',eligible.length+' / '+study.family,'Training data only'),tile('TRAINING',study.train,'Aligned daily closes'),tile('EVALUATION',study.test,'Unseen daily closes')])
  const rule=`<p>Require a positive hedge ratio, a 1–30 session half-life and an adjusted p-value ≤ 0.05. The screen tests residuals against ${n(study.trials)} simulated random walks and adjusts for all ${study.family} pairs.</p>`
  const message=!eligible.length?notice('No pair passed this screen. You can inspect excluded pairs to see why they failed. Their trade replays are diagnostic only.'):''
  const stats=table(['Training metric','Value'],[['Return correlation',n(p.correlation,3)],['Hedge ratio β',n(p.beta,3)],['Half-life · sessions',n(p.half_life,1)],['Residual DF statistic',n(p.df,3)],['Simulated p',n(p.pvalue,5)],['Bonferroni p',n(p.p_adjusted,5)]])
  const rows=sorted.map(s=>[btn(esc(qKey(s)),'qpair',qKey(s),s===p),n(s.correlation,3),n(s.beta,3),n(s.half_life,1),n(s.pvalue,5),n(s.p_adjusted,5),tag(s)])
  return head+`<section>${heading}<div class="cols"><div><p>Spread z-score · last value <b>${n(p.z,2)}</b> · dashed bands at ±2</p>${spread}${p.simulated?btn('Open trade replay →','qview','Stat arb'):'<small>Replay unavailable for this hedge ratio.</small>'}</div>${stats}</div></section>`+message+box('Pair screen · ordered by training results',rule+table(['Pair · inspect','Log return corr.','β','Half-life','Raw p','Adjusted p','Screen'],rows)+`<p class="s">A low simulated p-value depends on the random-walk assumptions. A pass alone cannot establish a profitable relationship.</p>`)
 }
 const noPass=!p.eligible?notice('Excluded by the training screen. This replay illustrates a rejected hypothesis. It is excluded from qualifying results.'):''
 if(!p.simulated)return `<section>${heading}${notice('No replay for this pair. A positive, estimable hedge ratio is required.')}</section>`
 const metrics=tiles([tile('NET RETURN',pct(p.net),`${n(study.cost)} bps round trip`),tile('MAX DRAWDOWN',qPct(p.dd),'Daily closing values'),tile('CLOSED TRADES',p.count,'Next-close fills'),tile('WIN RATE',qPct(p.win),'After modeled costs')])
 const equity=qPlot({series:[{data:p.curve,color:'#62e5c7'}],labels,marks:[100],title:'Simulated pair equity starting at 100'})
 const ledger=table(['Signal','Entry','Exit','Legs','Net','Exit reason'],p.trades.map(t=>[dt(t.signal),dt(t.entry),dt(t.exit),esc(t.side),pct(t.net),esc(t.reason)]),'No qualifying entry during the evaluation period.')
 return `<section>${heading}${noPass}</section>`+metrics+`<div class="half">${box('Spread z-score · ±2 bands',spread+'<small><b>● Entry</b> &nbsp; <span class="down">● Exit</span> &nbsp; Entry and spread exits use the previous close’s z-score.</small>')}${box('Simulated equity · base 100',equity+'<small>Fixed quantities until exit. Borrow availability, financing and margin are unmodeled.</small>')}</div>`+box('Trade log',`<p>Enter at the next close when 2 ≤ |z| &lt; 3.5. Exit on reversion to 0.5 toward the mean, an adverse 3.5, 20 sessions or the final close.</p>`+ledger)
}

function qPortfolio(p){
 if(!p?.models)return notice('Allocation results unavailable.')
 const names=Object.keys(p.models),key=quantUI.model
 const selected=p.models[key],benchmark=p.models['Equal weight']
 const rows=arr(p.models).map(([name,v])=>[btn(esc(name),'qmodel',name,name===key),qPct(v.est_vol),qPct(v.vol),pct(v.net),qPct(v.dd),qPct(Math.max(...Object.values(v.weights))*100)])
 const controls=`<div class="row">${qControl(names,key,'qmodel')}${btn('Simulate risk →','qview','Monte Carlo')}</div>`
 const helper=`<section>${controls}${qRange(p)}<p>${esc(p.note)}</p></section>`
 const chart=qPlot({series:[...(key==='Equal weight'?[]:[{data:[100,...benchmark.curve],color:'#efbe72'}]),{data:[100,...selected.curve],color:'#62e5c7'}],labels:[p.test_start,p.test_end],marks:[100],title:key+' held-out net wealth per 100'})
 const bars=arr(selected.weights).map(([s,v])=>`<div class="q-alloc"><span>${esc(s)}</span><div><div style="width:${100*v/p.cap}%"></div></div><b>${qPct(v*100)}</b></div>`).join('')
 const allocations=`<div class="cols">${box('Net growth of ₹100',`<small><b>● ${esc(key)}</b> ${key!=='Equal weight'?'<span class="amber"> &nbsp; ● Equal weight</span>':''} &nbsp; · &nbsp; ${p.test} sessions</small>`+chart)}${box('Entry weights',bars+`<small>Bars scale to the ${qPct(100*p.cap)} per-stock cap.</small>`)}</div>`
 const matrix=table(['Stock',...p.symbols.map(esc)],p.symbols.map((s,i)=>[esc(s),...p.corr[i].map((v,j)=>`<span class="q-cell" style="background:rgba(${v<0?'255,131,147':'98,229,199'},${i===j ? .04 : .07+.29*Math.abs(v)})">${n(v,3)}</span>`)]))
 return helper+allocations+box('Portfolio comparison',table(['Allocation','Training vol.','Realized vol.','Net return','Max drawdown','Largest weight'],rows)+`<p class="s">Minimum variance optimizes training risk. The evaluation period can produce a different ranking.</p>`)+box('Training correlations · daily simple returns',matrix)
}
function qScenarios(q){
 const names=Object.keys(q.simulations||{})
 if(!names.length)return notice('Scenarios unavailable for this sample.')
 const key=names.includes(quantUI.model)?quantUI.model:names[0]
 const runs=q.simulations[key],days=Object.keys(runs),r=runs[quantUI.period]||runs[days[0]]
 const controls=`<section><div class="row">${qControl(names,key,'qmodel')}<div class="actions"><small>Sessions</small>${qControl(days,String(r.horizon),'qperiod')}</div></div>
 <p>Resample ${r.history_days} daily returns through ${dt(q.portfolio.train_end)} in ${r.block}-session blocks. All stocks share the same sampled dates.</p>
 <div class="row"><small>${n(r.paths)} paths · seed ${r.seed} · gross, rebalanced daily</small><form id="q-budget" class="actions"><label for="q-inr">Starting ₹</label><input type="number" id="q-inr" min="1" max="1000000000" required step="1" value="${quantUI.capital}"><button type="submit">Apply</button></form></div></section>`
 const metrics=tiles([tile('LOSS FREQUENCY',qPct(r.loss_prob),'Below starting capital'),tile('MEDIAN RETURN',pct(r.p50),r.horizon+' sessions'),tile('TAIL LOSS · ES95',qPct(r.es95),'Worst 5% average, floored at 0'),tile('DRAWDOWN · P95',qPct(r.dd95),'Peak to trough by path')])
 const fan=qPlot({series:[1,3,2].map(i=>({data:r.fan.map(v=>v[i]),color:i===2?'#62e5c7':'#6b9fd5',thin:i!==2})),labels:['Day 0','Day '+r.horizon],marks:[100],band:true,title:'5th, 50th and 95th percentiles of simulated wealth'})
 const bands=`<div class="half">${box('Simulated growth · base 100',fan+'<small><b>● Median</b> &nbsp; Blue band covers the middle 90% of values at each session.</small>')}${box('Terminal returns · path counts',qBars(r)+'<small>Red bins end at or below zero. Grey spans zero. Green starts at or above zero.</small>')}</div>`
 const moneyRows=[['5th percentile',r.p05],['Median',r.p50],['95th percentile',r.p95]].map(([label,v])=>[label,pct(v),money(quantUI.capital*v/100),money(quantUI.capital*(1+v/100))])
 return controls+metrics+bands+box('Capital scenarios · '+money(quantUI.capital),table(['Outcome','Gross return','Change','End value'],moneyRows)+`<p>${esc(r.note)} The earlier calibration window deliberately excludes all evaluation outcomes. Use these scenarios for historical stress testing only.</p>`)
}
function quantView(){
 const q=D.quant
 if(!q)return notice('Preparing daily research. See Connections for the daily data status.')
 const banner=lines(q.errors)
 if(!q.pairStudy&&!q.portfolio)return box('Daily data required',banner)
 const view=quantUI.view,source=D.source==='demo'?'Fictional prices':'Yahoo Finance · adjusted daily closes'
 const controls=`<div class="q-controls"><div class="row">${qControl(['Pairs','Stat arb','Portfolio','Monte Carlo'],view,'qview')}<small>${source} · through ${dt(q.end)}</small></div>
 <p class="s">${q.universe.map(esc).join(' · ')} &nbsp; / &nbsp; ${n(q.count)} shared dates · ${n(q.excluded)} unmatched dates excluded · research only</p></div>`
 return `<div class="quant">${controls}${banner}${view==='Portfolio'?qPortfolio(q.portfolio):view==='Monte Carlo'?qScenarios(q):qPairs(q.pairStudy,view==='Stat arb')}</div>`
}
document.addEventListener('change',e=>{
 if(e.target.id==='q-picker'){quantUI.pair=e.target.value;render()}
})
document.addEventListener('submit',e=>{
 if(e.target.id!=='q-budget')return
 e.preventDefault()
 const v=$('q-inr').valueAsNumber
 if(Number.isInteger(v)&&v>=1&&v<=1e9){quantUI.capital=v;render()}
})
