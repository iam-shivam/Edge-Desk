'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path')
const source=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/canary.js'),'utf8')
const node={classList:{add(){}},isConnected:true,addEventListener(){}}
const ctx=vm.createContext({$:()=>node,n:String,esc:String,ops:{live:()=>false,badge:String,nav:String,
 cash:x=>'INR '+x,request(){throw Error('The offline canary page must not request network access')}}})
vm.runInContext(source+';this.desk=canaryDesk',ctx)
const desk=ctx.desk
for(const change of [
 d=>d.candidate=d.baseline,d=>d.time='today',d=>d.decision='HOLD',d=>d.applied=true,
 d=>d.stages[0].candidate.p95=Infinity,d=>d.stages[3].candidate.p99=3000,
 d=>d.stages[1].audit.cash+=1,d=>d.stages[2].primary=9,d=>d.reason='constructor',
 d=>d.budget.p95_ms=5000,d=>d.stages.pop(),d=>d.candidate.commit='<img onerror=foo()>',
 d=>d.stages[0].weight=101,d=>d.slot='/tmp/file',d=>d.traffic=0
]){
 const data=desk.example()
 change(data)
 assert.throws(()=>desk.validate(data))
}
const drift=desk.example('financial')
assert.match(desk.outcome(drift),/Return to baseline/)
assert.match(desk.progress(drift,2),/Stopped before this stage/)
assert.match(desk.inspect(drift.stages[2]),/Incomplete/)
drift.difference.field='<script>'
assert.throws(()=>desk.validate(drift))
const slow=desk.example('latency')
assert.match(desk.outcome(slow),/325 ms/)
slow.difference.candidate=20
assert.throws(()=>desk.validate(slow))
assert.match(desk.outcome(desk.example('unavailable')),/Hold release/)
desk.start().then(()=>{
 assert.match(node.innerHTML,/Ready to promote/)
 assert.match(node.innerHTML,/Fictional example/)
 assert.match(node.innerHTML,/80 \/ 80/)
 assert.match(node.innerHTML,/Command latency/)
 console.log('Canary decisions and report consistency passed')
}).catch(err=>{console.error(err);process.exitCode=1})
