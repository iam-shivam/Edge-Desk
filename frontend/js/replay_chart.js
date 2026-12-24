'use strict'
const replayCharts=(()=>{
 // One five-minute IST session. Only the revealed prefix enters this component.
 const count=75,width=count*10
 const fmt=new Intl.NumberFormat('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2})
 const rupees=v=>'₹'+fmt.format(v/100)
 const quantity=v=>v.toLocaleString('en-IN')
 const pc=x=>100*x/width+'%'
 const x=slot=>slot*10+5
 const round=value=>+value.toFixed(2)
 const clock=slot=>{
   const m=555+slot*5
   return String(Math.floor(m/60)).padStart(2,'0')+':'+String(m%60).padStart(2,'0')
 }
 function points(bars,fills,curve){
   // Approximate VWAP with the volume-weighted typical prices of observed bars.
   let total=0,volume=0,prev=-1
   const series=bars.map((bar,i)=>{
     const {open,high,low,close,volume:vol,time}=bar
     const pos=typeof time==='string'?time.slice(11,16):''
     const slot=((+pos.slice(0,2))*60+(+pos.slice(3,5))-555)/5
     const risk=curve[i]
     if(!Number.isInteger(slot)||slot<0||slot>=count||slot<=prev||clock(slot)!==pos||
        time.slice(0,10)!==bars[0].time.slice(0,10)||![open,high,low,close,vol].every(Number.isSafeInteger)||
        vol<0||low<=0||low>Math.min(open,close)||high<Math.max(open,close)||
        !Number.isFinite(risk?.equity)||!Number.isFinite(risk.drawdown_pct)||risk.drawdown_pct<0)return null
     prev=slot
     volume+=vol
     total+=vol*(high+low+close)/3
     return {slot,open,high,low,close,vol,avg:volume?total/volume:null,equity:risk.equity,
       dd:risk.drawdown_pct,trades:[]}
   })
   if(series.includes(null))return []
   for(const f of fills){
     if(Number.isInteger(f.bar)&&series[f.bar-1]&&['BUY','SELL'].includes(f.side)&&
        [f.price,f.qty].every(Number.isSafeInteger)&&f.qty>0&&f.price>0)series[f.bar-1].trades.push(f)
   }
   return series
 }
 function segments(series,key,y,floor=null){
   let result='',previous=-2
   for(const p of series){
     if(p[key]==null)continue
     if(previous!==p.slot-1){
       if(floor!=null&&previous>=0)result+=`V${floor}Z`
       result+=`M${x(p.slot)} ${floor==null?y(p[key]):floor}`
       if(floor!=null)result+=`V${y(p[key])}`
     }else result+=`L${x(p.slot)} ${y(p[key])}`
     previous=p.slot
   }
   if(floor!=null&&previous>=0)result+=`V${floor}Z`
   return result
 }
 function scale(lo,hi,top,bottom,pad){
   const gap=hi===lo?100:Math.max(2,(hi-lo)*pad)
   const min=lo-gap,max=hi+gap
   return {min,max,y:v=>round(top+(bottom-top)*(max-v)/(max-min))}
 }
 // Keep axis text outside the stretched SVG so numerals remain readable.
 const tick=(y,label)=>`<span class="rpc-tick" style="top:${y}px">${label}</span>`
 function grid(series,height,levels){
   const last=series.at(-1).slot
   let d='',gaps='',prev=-1
   for(const p of series){
     if(p.slot>prev+1)gaps+=`<rect class="rpc-gap" x="${10*(prev+1)}" width="${10*(p.slot-prev-1)}" height="${height}"/>`
     prev=p.slot
   }
   for(let slot=0;slot<count;slot+=12)d+=`M${slot*10} 0V${height}`
   for(const y of levels)d+=`M0 ${y}H${width}`
   return `<path class="rpc-rules" d="${d}"/>${gaps}<rect class="rpc-future" x="${(last+1)*10}" width="${(count-last-1)*10}" height="${height}"/><path class="rpc-head" d="M${(last+1)*10} 0V${height}"/>`
 }
 function market(series,vwap){
   const price=scale(Math.min(...series.map(p=>p.low)),Math.max(...series.map(p=>p.high)),10,203,.13)
   const maxVol=Math.max(...series.map(p=>p.vol))
   const levels=Array.from({length:5},(_,i)=>price.max-(price.max-price.min)*i/4)
   const candles=series.map(p=>{
     const at=x(p.slot),base=Math.min(price.y(p.open),price.y(p.close))
     const stretch=Math.max(1.3,Math.abs(price.y(p.open)-price.y(p.close)))
     const v=p.vol?Math.max(.8,round(p.vol*43/maxVol)):0
     return `<g class="${p.close===p.open?'rpc-even':p.close>p.open?'rpc-up':'rpc-down'}"><path d="M${at} ${price.y(p.high)}V${price.y(p.low)}"/>
      <rect x="${at-3.25}" y="${base}" width="6.5" height="${stretch}" rx=".6"/>
      <rect x="${at-3.25}" y="${262-v}" width="6.5" height="${v}" opacity=".45"/></g>`
   }).join('')
   let markers=''
   for(const p of series){
     for(const side of ['BUY','SELL']){
       if(!p.trades.some(f=>f.side===side))continue
       const buy=side==='BUY',y=price.y(buy?p.low:p.high)+(buy?5:-5),h=buy?10:-10
       markers+=`<path class="${buy?'rpc-buy':'rpc-sell'}" d="M${x(p.slot)} ${round(y)}l-5 ${h}h10Z"/>`
     }
   }
   const avg=vwap?`<path class="rpc-vwap" d="${segments(series,'avg',price.y)}"/>`:''
   const latest=series.at(-1)
   return `<div class="rpc-track"><svg id="replay-price" role="img" aria-label="Five-minute candles in rupees and volume in shares" viewBox="0 0 ${width} 262" preserveAspectRatio="none">
    ${grid(series,262,[...levels.map(price.y),213])}${candles}${avg}${markers}
    <circle class="rpc-end" cx="${x(latest.slot)}" cy="${price.y(latest.close)}" r="3"/></svg>
    ${levels.map(v=>tick(price.y(v),rupees(v))).join('')}${tick(222,'Vol · shares')}${tick(252,quantity(maxVol)+' max')}</div>`
 }
 function performance(series){
   const levels=series.map(p=>p.equity)
   const nav=scale(Math.min(...levels),Math.max(...levels),8,66,.09)
   const dd=Math.max(.01,...series.map(p=>p.dd))
   const loss=v=>round(79+36*v/dd)
   const latest=series.at(-1)
   return `<div class="rpc-track"><svg class="rpc-nav" role="img" aria-label="Paper equity in rupees and drawdown below peak in percent" viewBox="0 0 ${width} 122" preserveAspectRatio="none">
     ${grid(series,122,[8,66,79])}
     <path class="rpc-curve" d="${segments(series,'equity',nav.y)}"/>
     <circle class="rpc-end" cx="${x(latest.slot)}" cy="${nav.y(latest.equity)}" r="3"/>
     <path class="rpc-dd" d="${segments(series,'dd',loss,79)}"/>
     <path class="rpc-dd-edge" d="${segments(series,'dd',loss)}"/></svg>
     ${tick(8,rupees(nav.max))}${tick(64,rupees(nav.min))}${tick(81,'0%')}${tick(114,'−'+dd.toFixed(2)+'%')}</div>`
 }
 function hint(p,vwap){
   const fills=p.trades.slice(0,3).map(f=>`${f.side}  ${quantity(f.qty)} × ${rupees(f.price)}`)
   if(p.trades.length>3)fills.push(`+${p.trades.length-3} more fills`)
   return [`${clock(p.slot)} – ${clock(p.slot+1)} IST`,
     `Open     ${rupees(p.open)}`,`High      ${rupees(p.high)}`,`Low       ${rupees(p.low)}`,
     `Close     ${rupees(p.close)}`,`Volume  ${quantity(p.vol)}`,
     ...(vwap?[`VWAP   ${p.avg==null?'—':rupees(p.avg)}`]:[]),
     `Equity   ${rupees(p.equity)}`,`Drawdown   ${p.dd.toFixed(2)}%`,...fills].join('\n')
 }
 function replayCharts(bars,fills,curve,showVwap=true){
   if(!bars.length)return '<div class="empty">Step forward to reveal the first candle.</div>'
   const series=points(bars,fills,curve)
   if(!series.length)return '<div class="empty">Check the session timestamps and matching equity values.</div>'
   const last=series.at(-1)
   const summary=[['O',last.open],['H',last.high],['L',last.low],['C',last.close]].map(
      ([label,v])=>`<span>${label} <strong>${rupees(v)}</strong></span>`).join('')
   const labels=[0,12,24,36,48,60,75].map(i=>`<span style="left:${pc(i*10)}">${clock(i)}</span>`).join('')
   const hints=series.map(p=>`<span data-slot="${p.slot}">${hint(p,showVwap)}</span>`).join('')
   return `<div class="rpc-panel">
     <div class="rpc-labels"><strong>${clock(last.slot)} IST</strong>${summary}<span>V <strong>${quantity(last.vol)}</strong></span></div>
     <div class="rpc-plots" tabindex="0" role="group" aria-label="Inspect revealed bars with arrow keys. Times indicate candle opens in IST.">
      ${market(series,showVwap)}
      <div class="rpc-labels rpc-key"><span>▲ Buy</span><span>▼ Sell</span>
       ${showVwap?`<span class="amber" title="Volume-weighted average of typical prices on observed bars">VWAP ${last.avg==null?'—':rupees(last.avg)}</span>`:''}
       ${series.length!==last.slot+1?'<span class="amber">Gaps shaded</span>':''}</div>
      ${performance(series)}
      <div class="rpc-time">${labels}</div>
      <div class="rpc-cross" hidden></div><div class="rpc-level" hidden></div>
      <div data-rpc-tip role="status" hidden></div>
      <div class="rpc-hints" hidden>${hints}</div>
     </div>
     <div class="rpc-labels"><span class="rpc-blue">Equity ${rupees(last.equity)}</span><span class="down">Drawdown ${last.dd.toFixed(2)}%</span><span>5 min · IST</span></div>
   </div>`
 }
 function inspect(plots,slot,pointerY){
   const tip=plots.querySelector('[data-rpc-tip]'),line=plots.querySelector('.rpc-cross')
   const item=plots.querySelector(`[data-slot="${slot}"]`)
   tip.hidden=line.hidden=!item
   const level=plots.querySelector('.rpc-level')
   level.hidden=!item||pointerY==null
   if(!level.hidden)level.style.top=pointerY+'px'
   if(!item){delete plots.dataset.focusSlot;return}
   if(plots.dataset.focusSlot===String(slot))return
   plots.dataset.focusSlot=slot
   line.style.left=tip.style.left=pc(x(slot))
   tip.classList.toggle('rpc-left',slot>=count/2)
   tip.textContent=item.textContent
 }
 function interact(e){
   const plots=e.target.closest?.('.rpc-plots')
   if(!plots)return
   if(e.type==='pointerout'||e.type==='focusout'){
     if(!plots.contains(e.relatedTarget))inspect(plots,-1)
   }else if(e.type==='keydown'){
     if(e.key==='Escape')return inspect(plots,-1)
     if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return
     e.preventDefault()
     const slots=Array.from(plots.querySelectorAll('[data-slot]'),t=>+t.dataset.slot)
     const idx=slots.indexOf(+plots.dataset.focusSlot)
     if(e.key==='Home')inspect(plots,slots[0])
     else if(e.key==='End')inspect(plots,slots.at(-1))
     else if(idx===-1)inspect(plots,e.key==='ArrowLeft'?slots.at(-1):slots[0])
     else inspect(plots,slots[Math.max(0,Math.min(slots.length-1,idx+(e.key==='ArrowRight'?1:-1)))])
   }else{
     const rect=plots.getBoundingClientRect()
     inspect(plots,Math.floor((e.clientX-rect.left)*count/rect.width),
       e.target.closest('.rpc-track')?e.clientY-rect.top:null)
   }
 }
 if(typeof document!=='undefined'){
   for(const event of ['pointermove','pointerdown','pointerout','keydown','focusout'])document.addEventListener(event,interact)
 }
 if(typeof module!=='undefined'&&module.exports)module.exports={points,segments,replayCharts}
 return replayCharts
})()
