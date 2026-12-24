'use strict'

const assert=require('node:assert/strict')
const {analyse,presets}=require('../../frontend/js/payoff.js')
const leg=(type,strike,premium,side='BUY',qty=1)=>({type,strike,premium,side,qty})

const call=leg('ce',100,5)
const long=analyse([call])
assert.equal(long.gain,Infinity)
assert.equal(long.loss,5)
assert.deepEqual(long.zeros,[[105,105]])
assert.equal(long.pnl(0),-5)
assert.equal(long.pnl(120),15)
assert.equal(long.exposure.delta,null)
const short=analyse([{...call,side:'SELL',qty:2}],25,10)
assert.equal(short.net,-250)
assert.equal(short.gain,240)
assert.equal(short.loss,Infinity)
assert.equal(short.pnl(110),-260)
assert.deepEqual(short.zeros,[[104.8,104.8]])

const put=leg('pe',100,5)
const longPut=analyse([put])
assert.equal(longPut.gain,95)
assert.equal(longPut.loss,5)
assert.deepEqual(longPut.zeros,[[95,95]])
const shortPut=analyse([{...put,side:'SELL'}])
assert.equal(shortPut.loss,95)
assert.equal(shortPut.gain,5)
assert.equal(shortPut.pnl(0),-95)
assert.throws(()=>shortPut.pnl(-1),RangeError)
assert.deepEqual(analyse([call,put]).zeros,[[90,90],[110,110]])

// Spread width of ₹100 and ₹54 net debit.
const bull=analyse([leg('ce',7800,75),leg('ce',7900,21,'SELL')])
assert.equal(bull.gain,46)
assert.equal(bull.loss,54)
assert.deepEqual(bull.zeros,[[7854,7854]])
const bear=analyse([leg('pe',110,7),leg('pe',100,2,'SELL')],10,5)
assert.equal(bear.gain,45)
assert.equal(bear.loss,55)
assert.deepEqual(bear.zeros,[[104.5,104.5]])

const rows=[80,90,100,110,120].map(strike=>({strike,
 ce:{premium:Math.max(100-strike,0)+5-Math.abs(100-strike)/5},
 pe:{premium:Math.max(strike-100,0)+5-Math.abs(100-strike)/5}}))
const choices=presets(rows,100)
assert.equal(Object.keys(choices).length,7)
const condor=analyse(choices['Iron condor'])
assert.equal(condor.net,-4)
assert.equal(condor.gain,4)
assert.equal(condor.loss,6)
assert.deepEqual(condor.zeros,[[86,86],[114,114]])
assert.equal(condor.pnl(90),condor.pnl(110))

// Flat segments are entire intervals, including a possible infinite right endpoint.
assert.deepEqual(analyse([leg('ce',100,0)]).zeros,[[0,100]])
assert.deepEqual(analyse([leg('pe',100,0)]).zeros,[[100,Infinity]])
assert.deepEqual(analyse([call,{...call,side:'SELL'}]).zeros,[[0,Infinity]])
assert.deepEqual(analyse([leg('ce',110,0),leg('pe',90,0)]).zeros,[[90,110]])
assert.deepEqual(analyse([call,leg('ce',105,0,'SELL')]).zeros,[[105,Infinity]])
assert.deepEqual(analyse([call,leg('ce',105,0,'SELL')],1,1).zeros,[])
assert.deepEqual(analyse([leg('pe',100,100)]).zeros,[[0,0]])
assert.deepEqual(analyse([leg('ce',100,.1),leg('ce',100,.2),leg('ce',100,.3,'SELL',1)]).zeros,[[0,100]])

const position=analyse([
 {...call,qty:2,quote:{delta:0.5,gamma:0.3,theta:-2,vega:5,rho:1}},
 {...put,side:'SELL',quote:{delta:-0.5,gamma:0.1,theta:-1,vega:3,rho:null}}],20)
assert.deepEqual(position.exposure,{delta:30,gamma:10,theta:-60,vega:140,rho:null})

assert.deepEqual(presets([{strike:100,ce:null,pe:{premium:0}}],100),{})
assert.deepEqual(Object.keys(presets([{strike:100,ce:{premium:1},pe:null}],100)),['Long call'])
for(const invalid of [null,undefined,NaN,Infinity,-1,'']){
 assert.throws(()=>analyse([{...call,premium:invalid}]),RangeError)
}
for(const invalid of [0,-1,0.5,NaN]){
 assert.throws(()=>analyse([{...call,qty:invalid}]),RangeError)
 assert.throws(()=>analyse([call],invalid),RangeError)
}
assert.throws(()=>analyse([call],1,-1),RangeError)
assert.throws(()=>analyse([]),RangeError)
assert.throws(()=>analyse(Array(7).fill(call)),RangeError)
console.log('Payoff tests passed')
