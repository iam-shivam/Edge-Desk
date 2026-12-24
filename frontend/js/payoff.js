'use strict'

// Same-expiry vanilla options. Prices are INR per unit, quantities are unsigned.
const payoffView = (() => {
 const greeks = ['delta','gamma','theta','vega','rho']
 const signedUnits = (leg,multiplier) => (leg.side==='BUY'?1:-1)*leg.qty*multiplier
 const count = x => Number.isInteger(x) && x>0 && x<=1000000
 const price = x => Number.isFinite(x) && x>=0 && x<=1e9
 function analyse(legs,multiplier=1,cost=0){
  if(!Array.isArray(legs)||!legs.length||legs.length>6) throw RangeError('Choose one to six legs.')
  if(!count(multiplier)||legs.some(l=>!count(l.qty))) throw RangeError('Quantities and multiplier must be whole numbers from 1 to 10,00,000.')
  if(!price(cost)||legs.some(l=>!price(l.premium))) throw RangeError('Enter a premium for every leg and the total cost. Each amount must be between ₹0 and ₹1 billion.')
  if(legs.some(l=>!price(l.strike)||l.strike===0||!['BUY','SELL'].includes(l.side)||!['ce','pe'].includes(l.type))) throw RangeError('Check the strike, side and option type.')
  const units=legs.map(l=>signedUnits(l,multiplier))
  const net=legs.reduce((v,l,i)=>v+units[i]*l.premium,0)
  const strikes=[...new Set(legs.map(l=>l.strike))].sort((a,b)=>a-b)
  const tail=legs.reduce((v,l,i)=>l.type==='ce'?v+units[i]:v,0)
  const scale=legs.reduce((v,l,i)=>v+Math.abs(units[i])*(l.strike+l.premium),cost)
  if(scale>Number.MAX_SAFE_INTEGER/100) throw RangeError('Reduce size or premiums to keep the calculation accurate to paise.')
  const clean=x=>Math.abs(x)<Number.EPSILON*scale*4?0:x
  function pnl(spot){
   if(!Number.isFinite(spot)||spot<0) throw RangeError('Expiry spot must be non-negative.')
   return clean(legs.reduce((v,l,i)=>v+units[i]*Math.max(0,l.type==='ce'?spot-l.strike:l.strike-spot),-net-cost))
  }

  // The payoff is linear between strikes. Only the rightmost slope can be unlimited.
  const knots=[0,...strikes].map(x=>[x,pnl(x)])
  const values=knots.map(k=>k[1])
  const zeros=[]
  function zero(a,b=a){
   const previous=zeros.at(-1)
   if(previous && a===previous[1]) previous[1]=b
   else zeros.push([a,b])
  }
  knots.forEach(([x,y],i)=>{
   const [next,z]=knots[i+1]||[Infinity,tail]
   if(y===0) zero(x,z===0?next:x)
   else if(y*z<0) zero(next===Infinity?x-y/tail:x+(next-x)*(-y/(z-y)))
  })
  const exposure={}
  for(const g of greeks){
   exposure[g]=legs.every(l=>Number.isFinite(l.quote?.[g]))
    ?legs.reduce((v,l,i)=>v+units[i]*l.quote[g],0):null
  }
  return {net:clean(net),cost,pnl,strikes,zeros,exposure,
   gain:tail>0?Infinity:Math.max(0,...values),loss:tail<0?Infinity:Math.max(0,-Math.min(...values))}
 }

 function presets(rows,spot){
  const quoted=(r,t)=>price(r[t]?.premium)&&r[t].premium>0
  const calls=rows.filter(r=>quoted(r,'ce')), puts=rows.filter(r=>quoted(r,'pe'))
  const nearest=list=>list.reduce((best,r)=>!best||Math.abs(r.strike-spot)<Math.abs(best.strike-spot)?r:best,null)
  const leg=(row,type,side='BUY')=>({side,type,strike:row.strike,qty:1,premium:row[type].premium})
  const choices={}
  if(calls.length) choices['Long call']=[leg(nearest(calls),'ce')]
  if(puts.length) choices['Long put']=[leg(nearest(puts),'pe')]
  if(calls.length>=2){
   const i=calls.indexOf(nearest(calls.slice(0,-1)))
   choices['Bull call']=[leg(calls[i],'ce'),leg(calls[i+1],'ce','SELL')]
  }
  if(puts.length>=2){
   const i=puts.indexOf(nearest(puts.slice(1)))
   choices['Bear put']=[leg(puts[i],'pe'),leg(puts[i-1],'pe','SELL')]
  }
  const both=nearest(calls.filter(r=>quoted(r,'pe')))
  if(both) choices['Long straddle']=[leg(both,'ce'),leg(both,'pe')]
  const low=puts.filter(r=>r.strike<spot), high=calls.filter(r=>r.strike>spot)
  if(low.length && high.length) choices['Long strangle']=[leg(low.at(-1),'pe'),leg(high[0],'ce')]
  if(low.length>=2 && high.length>=2){
   choices['Iron condor']=[leg(low.at(-2),'pe'),leg(low.at(-1),'pe','SELL'),leg(high[0],'ce','SELL'),leg(high[1],'ce')]
  }
  return choices
 }

 if(typeof module!=='undefined' && module.exports) module.exports={analyse,presets}

 const rupees=x=>x===Infinity?'Unlimited':(x<0?'−':'')+'₹'+n(Math.abs(x))
 const sign=x=>x<0?'down':x>0?'up':'muted'
 const breaks=zeros=>zeros.map(([lo,hi])=>lo===hi?n(lo,4):hi===Infinity?`≥ ${n(lo,4)}`:`${n(lo,4)} – ${n(hi,4)}`).join(' · ')||'None'
 const root='payoff-builder'
 let key,spot,rows=[],choices={},legs=[],cost=0,multiplier=1,scenario,plot,preset,context
 function chart(model){
  const level=[spot,...model.strikes,...model.zeros.flat().filter(Number.isFinite)]
  const pad=Math.max(spot*0.015,(Math.max(...level)-Math.min(...level))*0.2)
  const low=Math.max(0,Math.min(...level)-pad),high=Math.max(...level)+pad
  const points=[low,...model.strikes,high].map(s=>[s,model.pnl(s)])
  const values=points.map(p=>p[1])
  const min=Math.min(0,...values),max=Math.max(0,...values)
  const margin=(max-min)*0.1||1
  const x=s=>90+700*(s-low)/(high-low)
  const y=v=>18+205*(max+margin-v)/(max-min+2*margin)
  const zero=y(0)
  const path=points.map(([s,v])=>`${x(s)},${y(v)}`).join(' ')
  const area=`90,${zero} ${path} 790,${zero}`
  const axes=[0,.25,.5,.75,1].map(f=>{
   const value=max-(max-min)*f,price=low+(high-low)*f
   return `<text x="${x(price)}" y="248" text-anchor="middle">${n(price)}</text>`+
    (max===min&&f>0?'':`<line x1="90" x2="790" y1="${y(value)}" y2="${y(value)}" stroke="var(--border)"/><text x="80" y="${y(value)+4}" text-anchor="end">${n(value)}</text>`)
  }).join('')
  const dots=model.zeros.map(([a,b])=>a===b
   ?`<circle cx="${x(a)}" cy="${zero}" r="4.5" fill="var(--amber)"><title>Break-even ${n(a,4)}</title></circle>`
   :`<line x1="${x(a)}" x2="${x(Math.min(b,high))}" y1="${zero}" y2="${zero}" stroke="var(--amber)" stroke-width="4"/>`).join('')
  const shade=(id,start,height,color)=>`<clipPath id="${id}"><rect x="90" y="${start}" width="700" height="${height}"/></clipPath>
    <g clip-path="url(#${id})"><polygon points="${area}" fill="${color}" opacity=".16"/><polyline points="${path}" fill="none" stroke="${color}" stroke-width="3" stroke-linejoin="round"/></g>`
  plot={x,y,model}
  if(!Number.isFinite(scenario)||scenario<low||scenario>high) scenario=spot
  const value=model.pnl(scenario)
  return `<div class="row po-legend"><span>Profit / loss in ₹</span><span>┊ Spot ${n(spot)} &nbsp; <span class="amber">● Break-even</span> &nbsp; <span class="up">■ Profit</span> &nbsp; <span class="down">■ Loss</span></span></div>
   <div class="chart"><svg id="payoff-expiry" viewBox="0 0 840 260" role="img" aria-label="Profit or loss at expiry by underlying price, in rupees">
    ${axes}<line x1="90" x2="790" y1="${zero}" y2="${zero}" stroke="var(--mute)"/>
    ${shade('po-positive',0,zero,'var(--a)')}${shade('po-negative',zero,225-zero,'var(--r)')}
    <line x1="${x(spot)}" x2="${x(spot)}" y1="18" y2="223" stroke="#bcd5f2" stroke-dasharray="5 5"/>
    ${dots}<circle id="po-cursor" cx="${x(scenario)}" cy="${y(value)}" r="6" stroke="white" stroke-width="2" fill="var(--bg)"/>
   </svg></div>
   <div class="po-slider">
    <label for="po-scenario">Expiry spot <strong id="po-level">${rupees(scenario)}</strong></label>
    <input type="range" id="po-scenario" min="${low}" max="${high}" step="any" value="${scenario}">
    <output for="po-scenario">P&amp;L <strong id="po-pnl" class="${sign(value)}">${rupees(value)}</strong></output>
   </div>`
 }
 function move(value){
  scenario=value
  const amount=plot.model.pnl(scenario)
  $('po-level').textContent=rupees(scenario)
  $('po-pnl').textContent=rupees(amount)
  $('po-pnl').className=sign(amount)
  $('po-cursor').setAttribute('cx',plot.x(scenario))
  $('po-cursor').setAttribute('cy',plot.y(amount))
 }
 function quote(l){
  return rows.find(r=>r.strike===l.strike)?.[l.type]
 }
 function setPremium(l){
  const p=quote(l)?.premium
  l.premium=price(p)&&p>0?p:null
 }
 function results(){
  let m
  try{
   m=analyse(legs.map(l=>({...l,quote:quote(l)})),multiplier,cost)
  }catch(e){
   if(!(e instanceof RangeError)) throw e
   return notice(esc(e.message))
  }
  const summary=tiles([
   tile(m.net===0?'Net premium':m.net>0?'Net debit':'Net credit',rupees(Math.abs(m.net)),'Before costs'),
   tile('Max gain',`<span class="up">${rupees(m.gain)}</span>`,'At expiry'),
   tile('Max loss',`<span class="down">${rupees(m.loss)}</span>`,'At expiry'),
   tile('Break-even ₹',`<span class="amber">${breaks(m.zeros)}</span>`,'Includes costs')
  ])
  const risk=table(['Position','Delta','Gamma','Theta / day','Vega / 1 pp','Rho / 1 pp'],
   [['Net',...greeks.map(g=>n(m.exposure[g],g==='gamma'?7:4))]])
  return summary+box('Expiry payoff',chart(m))+
   box('Net Greeks at current spot',risk+`<p>Signed exposure uses current chain Greeks and quantity × multiplier. Manual entry prices affect expiry P&amp;L only. A dash means a leg lacks that Greek. One pp is one percentage point.</p>`)
 }

 function number(name,value,field,index){
  const integer=['multiplier','qty'].includes(field)
  return `<label>${name}<input type="number" id="po-${field}${index==null?'':'-'+index}" data-po-field="${field}" min="${integer?1:0}" max="${integer?1000000:1e9}" step="${integer?1:'any'}" value="${esc(value??'')}" placeholder="Enter ${integer?'units':'₹'}"></label>`
 }
 function legControls(l,i){
  const select=(name,field,options)=>`<label>${name}<select data-po-field="${field}" aria-label="${name} for leg ${i+1}">${options.map(v=>`<option value="${v}" ${v===l[field]?'selected':''}>${field==='strike'?n(v,4):v.toUpperCase()}</option>`).join('')}</select></label>`
  const strikes=rows.map(r=>r.strike)
  if(!strikes.includes(l.strike)) strikes.push(l.strike)
  const current=quote(l)?.premium
  const mark=price(current)&&current>0?rupees(current):'Missing'
  return `<div class="po-leg" data-po-leg="${i}">
    ${select('Side','side',['BUY','SELL'])}${select('Type','type',['ce','pe'])}${select('Strike ₹','strike',strikes)}
    ${number('Quantity',l.qty,'qty',i)}${number('Premium ₹',l.premium,'premium',i)}
    <div><small>Chain price</small><div class="po-quote">${mark}</div></div>
    <button type="button" data-po-action="remove" aria-label="Remove leg ${i+1}" ${legs.length===1?'disabled':''}>Remove</button>
   </div>`
 }
 function newLeg(){
  return {...(choices['Long call']?.[0]||choices['Long put']?.[0]||{side:'BUY',type:'ce',qty:1,premium:null,strike:rows[0].strike})}
 }
 function choose(name){
  preset=name
  legs=choices[name]?.map(l=>({...l}))||[newLeg()]
  scenario=spot
 }
 const canTransfer=()=>context&&typeof riskDesk!=='undefined'&&riskDesk.canWrite()
 function controls(){
  const names=Object.keys(choices)
  const options=names.map(name=>btn(name,'po-preset',name,name===preset)).join('')
  const fields=`<div class="actions po-presets">${options||'<small>Enter premiums manually to model a strategy.</small>'}</div>
   ${legs.map(legControls).join('')}
   <div class="row po-actions">
    <div class="actions">
     <button type="button" data-po-action="add" ${legs.length>=6?'disabled':''}>+ Add leg</button>
     <button type="button" data-po-action="reprice" ${legs.some(l=>!price(quote(l)?.premium)||quote(l).premium<=0)?'disabled':''}>Use chain prices</button>
    </div>
    <div class="actions">${number('Units per quantity',multiplier,'multiplier')}${number('Total costs ₹',cost,'cost')}</div>
   </div>
   <p>One expiry, up to six legs. Premiums stay fixed until you edit them, change contracts or use chain prices. Set units to the contract lot size for lot-based quantities. Costs apply once to the whole position.</p>`
  const next=canTransfer()?
    '<button type="button" data-po-action="risk">Review in Portfolio risk →</button><p class="amber" id="po-transfer" role="status"></p>':''
  return box('Strategy builder',fields+next)+`<div id="payoff-results">${results()}</div>`
 }
 function refreshBuilder(){
  $(root).innerHTML=controls()
 }
 function handleClick(e){
  const b=e.target.closest('#payoff-builder button')
  if(!b) return
  e.stopPropagation()
  e.preventDefault()
  if(b.disabled) return
  const {poPreset,poAction}=b.dataset
  if(poAction==='risk'){
   if(!canTransfer())return
   try{
    analyse(legs,multiplier,cost)
    const d=context.snapshot
    const positions=legs.map(l=>{
     const iv=quote(l)?.iv
     if(!Number.isFinite(iv)||iv<=0)throw Error('Choose a quoted strike with a reliable IV for every leg.')
     return {symbol:d.symbol,kind:l.type.toUpperCase(),spot,strike:l.strike,units:signedUnits(l,multiplier),
       entry:l.premium,expiry:context.expiry,iv,rate:d.rate,dividend:d.dividend}
    })
    riskDesk.strategy({name:d.symbol+' '+(preset||'strategy'),origin:'strategy',as_of:d.as_of,
      quote_source:d.source,positions,costs:cost,cash:0})
   }catch(err){$('po-transfer').textContent=err.message}
   return
  }
  if(poPreset && choices[poPreset]) choose(poPreset)
  else {
   preset=null
   if(poAction==='add'&&legs.length<6) legs.push(newLeg())
   if(poAction==='remove'&&legs.length>1) legs.splice(+b.closest('[data-po-leg]').dataset.poLeg,1)
   if(poAction==='reprice') legs.forEach(setPremium)
  }
  refreshBuilder()
 }
 function handleInput(e){
  const el=e.target
  if(!el.closest('#payoff-builder')||el.tagName!=='INPUT') return
  e.stopPropagation()
  if(el.id==='po-scenario') return move(el.valueAsNumber)
  const field=el.dataset.poField
  const value=Number.isFinite(el.valueAsNumber)?el.valueAsNumber:null
  if(field==='multiplier') multiplier=value
  else if(field==='cost') cost=value
  else {
   legs[+el.closest('[data-po-leg]').dataset.poLeg][field]=value
   preset=null
   $(root).querySelector('[data-po-preset].active')?.classList.remove('active')
  }
  $('payoff-results').innerHTML=results()
 }
 function handleChange(e){
  const el=e.target
  if(!el.matches('#payoff-builder select')) return
  e.stopPropagation()
  const field=el.dataset.poField
  const l=legs[+el.closest('[data-po-leg]').dataset.poLeg]
  l[field]=field==='strike'?+el.value:el.value
  if(field!=='side') setPremium(l)
  preset=null
  refreshBuilder()
 }
 if(typeof document!=='undefined'){
  document.addEventListener('click',handleClick,true)
  document.addEventListener('input',handleInput,true)
  document.addEventListener('change',handleChange,true)
 }
 return function payoffView(chain,currentSpot,contextKey,snapshot=null){
  context=snapshot?{snapshot,expiry:chain.expiry}:null
  spot=currentSpot
  rows=(chain?.rows||[]).filter(r=>price(r.strike)&&r.strike>0).sort((a,b)=>a.strike-b.strike)
  if(!rows.length || !price(spot)||!spot) return notice('Choose a chain with a positive spot and at least one strike to build a payoff.')
  choices=presets(rows,spot)
  if(key!==contextKey||!legs.length){
   key=contextKey
   multiplier=1
   cost=0
   choose(['Iron condor','Long straddle','Bull call','Bear put',...Object.keys(choices)].find(name=>choices[name]))
  }
  return `<div id="${root}">${controls()}</div>`
 }

})()
