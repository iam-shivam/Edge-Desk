'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm')
const json=fs.readFileSync(__dirname+'/../../examples/benchmark.example.json','utf8')
const src=fs.readFileSync(__dirname+'/../../frontend/js/benchmark.js','utf8')
const esc=x=>String(x).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
const bench=vm.runInNewContext(src+'\nbenchmarkDesk',{esc,n:String,ops:{badge:esc},table:(_,rows)=>rows.join(' ')})
const demo=bench.parse(json)
assert.match(bench.body(demo,0),/Compare query plans/)
assert.match(bench.body(demo,1),/All six checks passed/)
assert.match(bench.body(demo,2),/Quote write/)
for(const change of [d=>d.schema='bogus',d=>d.stages=[],d=>d.stages[0].clients='12',
 d=>d.stages[0].routes.script={},d=>d.stages[0].checks.cash=false,d=>d.database.rows=-5,
 d=>d.database.comparisons[0].query='<img>',d=>d.stages[0].p99_ms=0]){
 const bad=JSON.parse(json)
 change(bad)
 assert.throws(()=>bench.parse(JSON.stringify(bad)))
}
const hostile=JSON.parse(json)
hostile.database.comparisons[0].after.plan=['<svg onload=alert(1)>']
const html=bench.body(bench.parse(JSON.stringify(hostile)),0)
assert.doesNotMatch(html,/<svg/)
assert.match(html,/&lt;svg/)
async function test(){
 const pane=bench.create(),handlers={},node={outerHTML:''}
 pane.attach({addEventListener:(key,fn)=>handlers[key]=fn,querySelector:()=>node})
 const read=file=>handlers.change({target:{id:'bench-file',files:[file]}})
 let resolve,called=false
 const old=read({size:12,text:()=>new Promise(r=>resolve=r)})
 await read({size:json.length,text:async()=>json})
 resolve('bad file')
 await old
 assert.match(pane.render(),/All six checks passed/)
 handlers.click({target:{closest:()=>({hasAttribute:()=>false,dataset:{stage:'2'}})}})
 assert(node.outerHTML.includes(String(demo.stages[2].p99_ms)))
 handlers.click({target:{closest:()=>({hasAttribute:()=>true})}})
 assert.doesNotMatch(pane.render(),/Compare query plans/)
 await read({size:262145,text:()=>{called=true}})
 assert(!called)
 assert.match(node.outerHTML,/Choose a valid/)
 assert.doesNotMatch(pane.render(),/Compare query plans/)
 console.log('Offline load reports, malformed input, escaping and stage controls passed')
}
test().catch(e=>{console.error(e);process.exitCode=1})
