'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const context=vm.createContext({ops:{}})
vm.runInContext(fs.readFileSync(path.join(__dirname,'../../frontend/js/exchange.js'),'utf8'),context)
const {depthFrame,depthEstimate}=context

const base={type:'snapshot',session:'A',sequence:7,symbol:'INFY',available:300000,
 bids:[{price:998,qty:3},{price:997,qty:4}],asks:[{price:1001,qty:2},{price:1010,qty:3}]}
const next={type:'delta',session:'A',sequence:8,previous:7,symbol:'INFY',
 bids:[{price:999,qty:4},{price:997,qty:0}],asks:[{price:1001,qty:1}]}
const frame=depthFrame(base,next)
assert.equal(frame.available,base.available)
assert.equal(frame.sequence,8)
assert.equal(frame.asks[0].qty,1)
assert.equal(base.asks[0].qty,2)
assert.equal(frame.bids.length,2)
assert.equal(frame.bids[0].price,999)
assert.equal(frame.bids[1].price,998)
assert.equal(depthFrame(null,next),null)
assert.equal(depthFrame(frame,next),null)
for(const change of [{session:'B'},{symbol:'TCS'},{sequence:12},{previous:6}]){
 assert.equal(depthFrame(base,{...next,...change}),null)
}
assert.equal(depthFrame(frame,base),base)
assert.equal(depthEstimate(frame,'BUY',10).value,1001+1010*3)
assert.equal(depthEstimate(frame,'BUY',2,1009).filled,1)
assert.equal(depthEstimate(frame,'SELL',5,998).value,999*4+998)
assert.equal(depthEstimate(frame,'SELL',5,1000).filled,0)
assert.equal(depthEstimate({...base,asks:[{price:1001,qty:2,own:1}]},'BUY',1).own,true)
console.log('Depth updates, gaps, price priority and displayed fill estimates passed.')
