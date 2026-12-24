'use strict'
// All option views use one source at a time. A refresh never substitutes demo
// prices for a missing feed or resets the user's imported quotes.
const dx = {view:'Chain & Greeks', symbol:'NIFTY', source:'demo', expiry:'', strike:null,
  kind:'ce', mode:'OTM', upload:null, version:0, stamp:'', editing:false, solve:'iv'}
const dxLive = () => !window.SNAPSHOT && document.body.dataset.paperDesk === 'true'
function dxStamp(){
 const feed = D.options?.[dx.symbol]
 return [D.source,!!D.derivativeExamples,dx.view==='Volatility models' && D.quant?.end,
   dx.view==='Volatility models' && arr(D.quant?.vol_models).length,
   dx.source==='broker' && [feed?.fetched,feed?.ok,feed?.note,feed?.analytics_error,
      Date.now()-Date.parse(feed?.fetched)>300000]].join('|')
}
function derivativesCurrent(){return dx.stamp===dxStamp()}
function dxData(){
 if(dx.source==='upload')return dx.upload
 if(dx.source==='broker')return D.options?.[dx.symbol]?.analytics
 return D.derivativeExamples?.[dx.symbol]
}
function dxSelection(){
 const data=dxData()
 if(!data)return {}
 const chain=data.chains.find(c=>c.expiry===dx.expiry)||data.chains[0]
 const nearest=target=>chain.rows.reduce((a,b)=>Math.abs(a.strike-target)<=Math.abs(b.strike-target)?a:b)
 const atm=nearest(data.spot),row=dx.strike===null?atm:nearest(dx.strike)
 dx.strike=row.strike
 dx.expiry=chain.expiry
 return {data,chain,atm,row,leg:row[dx.kind]}
}
function dxSelect(id,label,list,value){
 return `<label class="dx-select">${label}<select id="${id}">${list.map(([v,text])=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(text)}</option>`).join('')}</select></label>`
}
const dxNumber=(key,label,v)=>`<label class="dx-select">${label}<input type="number" name="${key}" step="any" value="${esc(v??'')}" required></label>`
function dxImportForm(){
 if(!dxLive())return notice('Open PaperDesk.cmd to import your own multi-expiry CSV. Saved reports and the research server display precomputed analytics.')
 const d=dx.upload
 return box('Import one chain snapshot',`<form id="dx-import">
 <div class="dx-form">
 ${dxSelect('dx-import-symbol','Index',[['NIFTY','NIFTY'],['BANKNIFTY','BANKNIFTY']],d?.symbol||dx.symbol)}
 <label class="dx-select">Observed in IST<input type="datetime-local" name="as_of" step="1" value="${esc(d?.as_of.slice(0,19)||'')}" required></label>
 ${dxNumber('spot','Spot · ₹',d?.spot)}${dxNumber('rate','Rate · %',d?.rate??6)}${dxNumber('dividend','Dividend · %',d?.dividend??1.2)}
 </div>
 <p>Use the same time and spot for all rows. Leave a missing premium blank. Use YYYY-MM-DD expiries and rupees per unit.</p>
 <div class="actions"><input type="file" name="chain" aria-label="Load CSV" accept=".csv,text/csv" required>
 <button class="active" type="submit">Calculate chain</button>
 ${d?btn('Cancel','dx-edit','cancel')+btn('Forget CSV','dx-edit','clear'):''}</div>
 <p><code>expiry,strike,ce_ltp,pe_ltp</code> · UTF-8 · 400 rows · 64 KiB</p>
 <small>Try examples/chain.example.csv with NIFTY at ₹25,000 on 6 Jan 2026 at 15:30 IST. This file is fictional. The local server processes your data in memory. Reloading the page clears it.</small>
 <div role="status"></div></form>`)
}
function dxBar(s){
 const {data:d,chain}=s
 const types=[['demo','Synthetic example'],['broker','Monetry / Angel One'],['upload','Your CSV']]
 const source=dxSelect('dx-source','Quotes',types,dx.source)
 let fields=source
 if(dx.source!=='upload')fields+=dxSelect('dx-symbol','Index',[['NIFTY','NIFTY'],['BANKNIFTY','BANKNIFTY']],dx.symbol)
 else if(d)fields+=`<strong>${esc(d.symbol)}</strong>`+btn('Manage CSV','dx-edit','edit')
 if(d&&!dx.editing)fields+=dxSelect('dx-expiry','Expiry',d.chains.map(c=>[c.expiry,`${c.expiry} · ${n(c.days,3)} d`]),chain.expiry)
 let note=''
 if(d&&!dx.editing){
   const old=dx.source==='broker' && Date.now()-Date.parse(d.as_of)>300000
   const tag=d.simulated?'FICTIONAL':dx.source==='broker'?(old?'STALE FETCH':'RETRIEVED'):'USER DATA'
   note=`<div class="dx-meta"><i>${tag}</i> <strong>₹${n(d.spot)}</strong> spot · ${dt(d.as_of)} IST · ${n(d.rate,4)}% rate · ${n(d.dividend,4)}% yield</div>`
 }
 return `<div class="dx-bar"><div class="actions">${fields}</div>${note}</div>`
}
const dxUnits=[['delta','Delta','Per ₹1 in spot',4],['gamma','Gamma','Delta per ₹1',7],
 ['theta','Theta','₹ per day',3],['vega','Vega','₹ per 1 vol point',3],['rho','Rho','₹ per 1 rate point',3]]
function dxGreeks(v){
 return `<div class="dx-greeks">${dxUnits.map(([key,name,unit,p])=>`<div><small class="cap">${name}</small><strong>${n(v?.[key],p)}</strong><small>${unit}</small></div>`).join('')}</div>`
}
// Plot real x distances, not row numbers. An absent IV breaks the line.
function dxCurve(points,label,focus,color='#62e5c7'){
 const valid=points.filter(([,v])=>Number.isFinite(v))
 if(!valid.length)return notice('No reliable IV estimates for this slice.')
 const values=valid.map(p=>p[1]), xs=points.map(p=>p[0])
 const pad=Math.max(.08,(Math.max(...values)-Math.min(...values))*.14)
 const min=Math.min(...values)-pad, max=Math.max(...values)+pad
 const x=v=>points.length===1?247:18+456*(v-xs[0])/(xs.at(-1)-xs[0])
 const y=v=>14+142*(max-v)/(max-min)
 let shapes='',path='',dots='',next='M'
 for(let i=0;i<=3;i++){
   const v=min+(max-min)*i/3
   shapes+=`<path d="M18 ${y(v)}H474" stroke="#26384c"/><text x="484" y="${y(v)+4}">${qPct(v,2)}</text>`
 }
 for(const [a,v] of points){
   if(!Number.isFinite(v)){next='M';continue}
   path+=`${next}${x(a)} ${y(v)} `
   next='L'
   if(a===focus)shapes+=`<path d="M${x(a)} 12V158" stroke="#e5bc78" stroke-dasharray="3 4"/>`
   dots+=`<circle cx="${x(a)}" cy="${y(v)}" r="${a===focus?5:3.2}" fill="${a===focus?'#f0c477':color}"><title>${n(a,4)} · ${qPct(v,4)}</title></circle>`
 }
 return `<svg class="dx-curve" viewBox="0 0 560 194" role="img" aria-label="${esc(label)}">${shapes}
 <path fill="none" stroke="${color}" stroke-width="2.3" stroke-linejoin="round" d="${path}"/>${dots}
 <text x="12" y="183">${n(xs[0],3)}</text><text x="248" y="183" text-anchor="middle">${esc(label)}</text>
 <text x="474" y="183" text-anchor="end">${xs.length>1?n(xs.at(-1),3):''}</text></svg>`
}
function dxPanel(s){
 const {data:d,chain,row,leg,atm}=s
 const kind=qControl(['CE','PE'],dx.kind.toUpperCase(),'dx-kind')
 const pick=dxSelect('dx-strike','Strike',chain.rows.map(r=>[r.strike,n(r.strike)]),row.strike)
 const header=`<div class="row"><div class="actions">${pick}${kind}</div><small>Long · per unit</small></div>`
 const stats=`<div class="dx-price"><strong>${money(leg?.premium)}</strong> premium <b>${qPct(leg?.iv,3)}</b> IV</div>`
 const why=!leg?'There is no premium on this side.':leg.error?`Unavailable IV · ${esc(leg.error)}`:''
 const left=`<section>${header}${stats}${dxGreeks(leg)}${why?notice(why):''}</section>`
 const smile=dxCurve(chain.rows.map(r=>[r.strike,r[dx.kind]?.iv]),'Strike · ₹',row.strike)
 const right=box(`${dx.kind.toUpperCase()} smile · annualized IV`,smile)
 const cell=(r,k)=>r[k]?`<button class="dx-quote ${r===row&&k===dx.kind?'active':''}" data-dx-quote="${k}" data-strike="${r.strike}" aria-label="${k.toUpperCase()} ${r.strike} premium ${r[k].premium}">${n(r[k].premium,4)}</button>`:'—'
 const iv=v=>v?.error?`<span class="amber" title="${esc(v.error)}">Invalid</span>`:qPct(v?.iv)
 const grid=table(['Call ₹','IV','Δ','Θ / day','Strike','Θ / day','Δ','IV','Put ₹'],chain.rows.map(r=>[
   cell(r,'ce'),iv(r.ce),n(r.ce?.delta,3),n(r.ce?.theta),`<strong class="${r===row?'up':''}">${n(r.strike)}</strong>${r===atm?' <small>ATM</small>':''}`,
   n(r.pe?.theta),n(r.pe?.delta,3),iv(r.pe),cell(r,'pe')]))
 const invalid=chain.rows.flatMap(r=>[r.ce,r.pe]).filter(v=>v?.error).length
 return `<div class="half">${left}${right}</div>`+box('Option chain · '+esc(chain.expiry),
   `<div class="dx-grid">${grid}</div><p>Select a premium to inspect all five Greeks. ATM marks the strike nearest spot. IV uses the observed premium under Black–Scholes–Merton.</p>`+
   (invalid?notice(`${invalid} premiums have no reliable IV at these assumptions. Select a flagged quote to inspect it.`):''))
}
function dxSurface({data:d,chain,row}){
 const strikes=[...new Set(d.chains.flatMap(c=>c.rows.map(r=>r.strike)))].sort((a,b)=>a-b)
 const side=k=>dx.mode==='OTM'?(k<d.spot?'pe':'ce'):dx.mode.toLowerCase()
 const matrix=d.chains.map(c=>new Map(c.rows.map(r=>[r.strike,r[side(r.strike)]?.iv])))
 const values=matrix.flatMap(m=>[...m.values()]).filter(Number.isFinite)
 const options=qControl(['OTM','CE','PE'],dx.mode,'dx-mode')
 const hint=dx.mode==='OTM'?'Uses puts below spot and calls at or above spot.':'Uses '+(dx.mode==='CE'?'calls':'puts')+' across all strikes.'
 if(!values.length)return options+notice('No reliable IV for these quotes. Check premiums and assumptions or try another side.')
 const low=Math.min(...values),high=Math.max(...values)
 const shade=v=>Math.min(8,Math.floor(9*(v-low)/(high-low||1)))
 const sel=matrix[d.chains.indexOf(chain)].get(row.strike)
 const selection=`<div class="row">${options}<div>${esc(chain.expiry)} · ₹${n(row.strike)} ${side(row.strike).toUpperCase()} &nbsp; <b>${qPct(sel,4)}</b></div></div>`
 const guide=`<small>${hint} A dash means no usable observation. All values are annualized percentages.</small>`
 const slice=dxCurve(strikes.map(k=>[k,matrix[d.chains.indexOf(chain)].get(k)]),'Strike · ₹',row.strike)
 const term=dxCurve(d.chains.map((c,i)=>[c.days,matrix[i].get(row.strike)]),'Days to expiry',chain.days,'#92bdff')
 const smile=box(`IV smile · ${esc(chain.expiry)}`,slice)
 if(d.chains.length===1)return box('Single expiry',selection+`<p>This snapshot supports one smile. Import a CSV with more expiries to compare maturities.</p>`+guide)+smile
 const cell=(c,i,k)=>{
   const v=matrix[i].get(k)
   if(!Number.isFinite(v))return '<td>—</td>'
   const active=k===row.strike&&c===chain
   const label=`${c.expiry} · ₹${n(k)} ${side(k).toUpperCase()} · ${qPct(v,4)}`
   return `<td><button class="dx-c${shade(v)}" data-dx-point="${esc(c.expiry)}" data-strike="${k}" aria-pressed="${active}" aria-label="${label}" title="${label}">${n(v,2)}</button></td>`
 }
 const lattice=`<div class="dx-map scroll"><table><thead><tr><th>Strike ↓</th>${d.chains.map(c=>`<th>${esc(c.expiry)}<br><small>${n(c.days,2)} days</small></th>`).join('')}</tr></thead><tbody>${strikes.map(k=>`<tr><th class="${k===row.strike?'up':''}">${n(k)}</th>${d.chains.map((c,i)=>cell(c,i,k)).join('')}</tr>`).join('')}</tbody></table></div>`
 const scale=`<div class="dx-scale"><small>${qPct(low)}</small><span></span><small>${qPct(high)}</small></div>`
 const summary=`<div class="row dx-legend"><small>Choose a cell to explore its strike and expiry · ${values.length} of ${strikes.length*d.chains.length} points</small>${scale}</div>`
 return box('Implied volatility surface',selection+summary+`<div class="dx-surface">${lattice}<div class="dx-slices"><h3>Smile · ${esc(chain.expiry)}</h3>${slice}<h3>Term structure · ₹${n(row.strike)}</h3>${term}</div></div><p>${guide}</p>`)
}
function dxWhatIf({data:d,chain,row,leg}){
 if(!dxLive())return notice('Start PaperDesk.cmd to price hypothetical options or estimate IV from a premium. You can inspect precomputed Greeks, the IV surface and payoff charts here.')
 const solve=dx.solve==='premium'
 return box('European option calculator',`<div class="row">
 <div class="actions">${btn('Price from IV','dx-solve','iv',!solve)}${btn('IV from premium','dx-solve','premium',solve)}</div>
 <small>Black–Scholes–Merton · independent of your chain</small></div>
 <form id="dx-whatif"><div class="dx-form">
 ${dxSelect('dx-contract','Option',[['CE','Call (CE)'],['PE','Put (PE)']],dx.kind.toUpperCase())}
 ${dxNumber('spot','Spot · ₹',d.spot)}${dxNumber('strike','Strike · ₹',row.strike)}
 ${dxNumber('days','Calendar days',+chain.days.toFixed(8))}
 ${dxNumber('rate','Rate · %',d.rate)}${dxNumber('dividend','Dividend · %',d.dividend)}
 ${solve?dxNumber('premium','Premium · ₹',leg?.premium):dxNumber('iv','IV · %',leg?.iv?+leg.iv.toFixed(7):'')}
 <button type="submit" class="active">${solve?'Infer IV':'Price contract'}</button></div>
 <div role="status"></div></form>
 <p>Enter annual percentages for volatility, continuously compounded rates and dividend yield. A price on or outside the theoretical bounds cannot produce a reliable IV. All amounts are per unit.</p>`)
}
function derivativesView(){
 dx.stamp=dxStamp()
 const nav=qControl(['Chain & Greeks','IV surface','Strategy payoff','Volatility models','Calculator'],dx.view,'dx-view')
 const wrap=html=>`<div id="derivatives-lab">${nav}${html}</div>`
 if(dx.view==='Volatility models')return wrap(volatilityView())
 const s=dxSelection(),bar=dxBar(s)
 if(dx.source==='upload'&&(!s.data||dx.editing))return wrap(bar+dxImportForm())
 if(!s.data){
   const flow=D.options?.[dx.symbol]
   const msg=dx.source==='broker'?(window.SNAPSHOT||D.source==='demo'?'Broker data is disabled in this report or demo. Use the running Monetry feed with Angel One.':flow?.analytics_error||flow?.note||'Waiting for a Monetry option chain.'):'Waiting for the example chain.'
   return wrap(bar+notice(esc(msg)))
 }
 const {data:d,chain}=s
 const warning=dx.source==='broker'?notice('Nearest expiry only. Fetch time is shown because trade timestamps are unavailable. Last prices can be stale or asynchronous. Rate and yield are illustrative.'):''
 let panel
 if(dx.view==='Strategy payoff')panel=payoffView(chain,d.spot,[dx.source,d.symbol,chain.expiry,dx.source==='upload'?dx.version:0].join('|'),d)
 else if(dx.view==='Calculator')panel=dxWhatIf(s)
 else if(dx.view==='IV surface')panel=dxSurface(s)
 else panel=dxPanel(s)
 return wrap(bar+warning+panel+`<small>European contracts · ACT/365 · 15:30 IST expiry assumption · research only</small>`)
}
function dxRender(){
 if(tab!==16)return
 dx.stamp=''
 render()
}
function dxReset(){dx.expiry='';dx.strike=null;dx.editing=false}
document.addEventListener('click',e=>{
 const el=e.target.closest('#derivatives-lab button')
 if(!el||el.form&&el.type==='submit')return
 const z=el.dataset
 if(!Object.keys(z).some(k=>k.startsWith('dx')))return
 e.stopPropagation()
 if(z.dxView)dx.view=z.dxView
 if(z.dxKind)dx.kind=z.dxKind.toLowerCase()
 if(z.dxMode)dx.mode=z.dxMode
 if(z.dxSolve)dx.solve=z.dxSolve
 if(z.dxEdit){
   dx.editing=z.dxEdit==='edit'
   if(z.dxEdit==='clear'){dx.upload=null;dxReset()}
 }
 if(z.dxPoint){
   dx.expiry=z.dxPoint
   dx.strike=+z.strike
   dx.kind=dx.mode==='OTM'?(dx.strike<dxData().spot?'pe':'ce'):dx.mode.toLowerCase()
 }
 if(z.dxQuote){dx.strike=+z.strike;dx.kind=z.dxQuote}
 dxRender()
},true)
document.addEventListener('change',e=>{
 const {id,value}=e.target
 if(id==='dx-source'){dx.source=value;dxReset()}
 else if(id==='dx-symbol'){dx.symbol=value;dxReset()}
 else if(id==='dx-expiry')dx.expiry=value
 else if(id==='dx-strike')dx.strike=+value
 else if(id==='vol-stock')setVolStock(value)
 else return
 dxRender()
})
document.addEventListener('input',e=>{
 if(e.target.closest('#dx-whatif'))$('dx-whatif').querySelector('[role=status]').replaceChildren()
})
async function dxPost(route,data){
 const request=await fetch('/api/v1/paper',{cache:'no-store'})
 if(!request.ok)throw Error('The Paper Desk server is unavailable.')
 const token=(await request.json()).csrf
 const response=await fetch('/api/v1/derivatives/'+route,{method:'POST',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':token},body:JSON.stringify(data)})
 const result=await response.json()
 if(!response.ok)throw Error(result.detail||'Could not calculate the result.')
 return result
}
document.addEventListener('submit',async e=>{
 const form=e.target,importing=form.id==='dx-import'
 if(!importing&&form.id!=='dx-whatif')return
 e.preventDefault()
 const status=form.querySelector('[role=status]'),fd=new FormData(form)
 const controls=[...form.elements]
 controls.forEach(c=>c.disabled=true)
 status.textContent='Calculating…'
 try{
   const data={spot:+fd.get('spot'),rate:+fd.get('rate'),dividend:+fd.get('dividend')}
   if(importing){
     const file=fd.get('chain')
     if(!file?.size||file.size>65536)throw Error('Select a nonempty CSV up to 64 KiB.')
     const payload={...data,symbol:form.querySelector('select').value,as_of:fd.get('as_of'),
       csv_text:new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())}
     const result=await dxPost('chain',payload)
     if(!form.isConnected)return
     dx.upload=result
     dx.version++
     dxReset()
     dxRender()
   }else{
     const result=await dxPost('price',{...data,kind:form.querySelector('select').value,
       days:+fd.get('days'),strike:+fd.get('strike'),[dx.solve]:+fd.get(dx.solve)})
     status.innerHTML=`<div class="dx-price"><strong>${money(result.price)}</strong> model price <b>${qPct(result.iv,5)}</b> IV</div>`+dxGreeks(result)
   }
 }catch(err){
   status.textContent=err.message||'Calculation unavailable.'
 }finally{
   controls.forEach(c=>c.disabled=false)
 }
})
