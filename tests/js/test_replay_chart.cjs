'use strict'
const assert=require('node:assert/strict')
const {points,segments,replayCharts}=require('../../frontend/js/replay_chart.js')
const candle=(hhmm,price,volume)=>({time:'2025-02-14T'+hhmm+':00+05:30',
  open:price-3,high:price+20,low:price-20,close:price,volume})
const risk=(equity,drawdown_pct)=>({equity,drawdown_pct})
const bars=[candle('09:15',10000,0),candle('09:20',10010,60),candle('09:30',10040,30)]
const curve=[risk(10000000,0),risk(9995000,.05),risk(10000100,0)]
const fills=[{bar:2,order_id:1,side:'BUY',price:10012,qty:15,fee:50},
  {bar:3,order_id:2,side:'SELL',price:10032,qty:9,fee:35}]
const data=points(bars,fills,curve)
assert.deepEqual(data.map(p=>p.slot),[0,1,3])
assert.deepEqual(data.map(p=>p.avg),[null,10010,10020])
assert.equal(data[1].trades[0].qty,15)
assert.equal(segments(data,'equity',v=>v),'M5 10000000L15 9995000M35 10000100')
assert.equal(segments(data,'avg',v=>v),'M15 10010M35 10020')
const prefix=replayCharts(bars.slice(0,2),fills,curve,true)
assert.ok(prefix.includes('class="rpc-buy"')&&!prefix.includes('class="rpc-sell"'))
assert.ok(prefix.includes('BUY  15 × ₹100.12'))
assert.ok(!prefix.includes('₹100.40')&&!prefix.includes('₹1,00,001.00'))
assert.ok(prefix.includes('class="rpc-future" x="20" width="730"'))
const all=replayCharts(bars,fills,curve,true)
assert.ok(all.includes('class="rpc-sell"')&&all.includes('class="rpc-gap" x="20" width="10"'))
assert.ok(all.includes('VWAP ₹100.20')&&all.includes('Drawdown   0.05%'))
assert.ok(all.includes('09:30 – 09:35 IST'))
assert.ok(!replayCharts(bars,fills,curve,false).includes('VWAP'))
assert.match(replayCharts([],[],[]),/Step forward/)
assert.match(replayCharts(bars,[],[]),/Check the session/)
assert.match(replayCharts([bars[0],bars[0]],[],curve),/Check the session/)
const flat=Array.from({length:75},(_,i)=>{
  const minute=555+5*i
  const label=String(Math.floor(minute/60)).padStart(2,'0')+':'+String(minute%60).padStart(2,'0')
  return {...candle(label,100,0),open:100,high:100,low:100}
})
const session=replayCharts(flat,[],flat.map(()=>risk(10000000,0)))
assert.ok(session.includes('15:25 – 15:30 IST'))
assert.ok(session.includes('class="rpc-future" x="750" width="0"'))
assert.equal((session.match(/class="rpc-even"/g)||[]).length,75)
for(const html of [prefix,all,session])assert.doesNotMatch(html,/Infinity|NaN|undefined|onmouseover/)

// Keyboard inspection skips missing slots. Moving into a hidden bar clears the tooltip.
const events={}
require('node:vm').runInNewContext(require('node:fs').readFileSync(require.resolve('../../frontend/js/replay_chart.js'),'utf8'),
  {document:{addEventListener:(type,fn)=>{events[type]=fn}}})
const tip={style:{},classList:{toggle(){}}},line={style:{}},level={style:{}}
const hints=data.map(p=>({dataset:{slot:String(p.slot)},textContent:'bar '+p.slot}))
const plots={
  dataset:{},getBoundingClientRect:()=>({left:10,top:30,width:750}),
  querySelectorAll:()=>hints,querySelector:s=>({
    '[data-rpc-tip]':tip,'.rpc-cross':line,'.rpc-level':level
  })[s]||hints.find(t=>s==='[data-slot="'+t.dataset.slot+'"]')
}
const target={closest:()=>plots}
events.pointermove({type:'pointermove',target,clientX:25,clientY:80})
assert.equal(tip.textContent,'bar 1')
assert.equal(level.style.top,'50px')
assert.equal(tip.style.left,line.style.left)
events.keydown({type:'keydown',target,key:'ArrowRight',preventDefault(){}})
assert.equal(tip.textContent,'bar 3')
assert.ok(level.hidden)
events.pointermove({type:'pointermove',target,clientX:140,clientY:80})
assert.ok(tip.hidden&&line.hidden)
console.log('Replay charts passed')
