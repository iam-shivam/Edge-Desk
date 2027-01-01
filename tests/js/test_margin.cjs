'use strict'
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs'),vm=require('node:vm')
const read=p=>fs.readFileSync(path.resolve(__dirname,'../..',p),'utf8')
const fixture=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0]).marginExample
assert.equal(fixture.mode,'paper')
assert.equal(fixture.status,'RECOVERED')
assert.equal(fixture.equity,750000)
assert.equal(fixture.available,50000)
assert.equal(fixture.history[1].shortfall,260000)
const esc=x=>String(x).replaceAll('<','&lt;').replaceAll('>','&gt;')
const ctx=vm.createContext({esc,table:(heads,rows)=>rows.flat().join(' '),ops:{badge:String,cash:String,pnl:String,
 nav:()=>'',request(){throw Error('Unexpected HTTP call')},live:()=>false}})
vm.runInContext(read('frontend/js/margin.js')+';this.desk=marginDesk',ctx)
const markup=ctx.desk.markup
for(let tab=0;tab<5;tab++){
 const offline=markup(fixture,tab,false)
 assert.match(offline,/Recorded example/)
 assert.doesNotMatch(offline,/Review reservation|Review units|Confirm simulation|Review haircut|Review policy|Reset simulation/)
}
assert.match(markup(fixture,0,true),/Review reservation/)
assert.match(markup(fixture,1,true),/Review haircut/)
assert.match(markup(fixture,2,true),/Volatility add-on/)
assert.match(markup(fixture,4,true),/Review policy/)
const breach={...fixture,call:{id:4,deadline:1800000360},status:'RESTRICTED'}
assert.doesNotMatch(markup(breach,0,true),/Review reservation/)
assert.match(markup(breach,0,true),/Margin call #4/)
const preview={body:{action:'pledge'},result:{...fixture,receipt:fixture.history[0]}}
assert.match(markup(fixture,1,true,preview),/Confirm simulation/)
assert.doesNotMatch(markup(fixture,1,true,preview),/Review units/)
assert.doesNotMatch(markup({...fixture,history:[{...fixture.history[0],message:'<script>bad</script>'}]},3,true),/<script>/)
ctx.accessDesk={team:()=>true}
assert.match(markup(fixture,1,true,preview),/Request approval/)
assert.doesNotMatch(markup(fixture,1,true,preview),/Confirm simulation/)
console.log('Margin Centre offline example, call controls, previews and escaping passed')
