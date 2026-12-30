'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path')
const source=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/resilience.js'),'utf8')
const escape=x=>String(x).replaceAll('<','&lt;').replaceAll('>','&gt;')
const node={classList:{add(){}},isConnected:true,addEventListener(){},setAttribute(){},removeAttribute(){}}
const ctx=vm.createContext({$:()=>node,n:String,esc:escape,ops:{live:()=>false,badge:String,nav:String,
 cash:String,request(){throw Error('Offline preview must not issue HTTP requests')}}})
vm.runInContext(source+';this.desk=resilienceDesk',ctx)
const desk=ctx.desk
const saved=desk.fixture()
assert.equal(saved.results.length,8)
const malformed=change=>{
 const input=JSON.parse(JSON.stringify(saved))
 change(input)
 assert.throws(()=>desk.report(input))
}
malformed(x=>x.results.pop())
malformed(x=>x.results[1].id=x.results[0].id)
malformed(x=>x.results[0].ok=false)
malformed(x=>x.budget_seconds=1)
malformed(x=>x.seconds=Infinity)
malformed(x=>x.results[0].seconds=-1)
malformed(x=>x.results[0].id='constructor')
saved.passed=false
saved.results[0].ok=false
saved.results[0].detail='<img src=x onerror=boom()>'
const failure=desk.gate(desk.report(saved),false)
assert.match(failure,/Failed/)
assert.match(failure,/&lt;img/)
assert.doesNotMatch(failure,/<img/)
desk.start().then(()=>{
 assert.match(node.innerHTML,/Recovery blocked/)
 assert.match(node.innerHTML,/Missing revisions/)
 assert.match(node.innerHTML,/Fictional example/)
 assert.match(node.innerHTML,/Concurrent duplicate orders/)
 assert.doesNotMatch(node.innerHTML,/id="rs-decision"/)
 console.log('Recovery preview and report validation passed')
}).catch(e=>{console.error(e);process.exitCode=1})
