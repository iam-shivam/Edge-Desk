'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path')
const source=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/deployments.js'),'utf8')
const escape=x=>String(x).replaceAll('<','&lt;').replaceAll('>','&gt;')
const node={classList:{add(){}},isConnected:true,addEventListener(){}}
const ctx=vm.createContext({$:()=>node,n:String,esc:escape,ops:{live:()=>false,badge:String,nav:String,
 request(){throw Error('Offline preview issued an HTTP request')}}})
vm.runInContext(source+';this.desk=deploymentDesk',ctx)
const desk=ctx.desk
for(const mutate of [
 x=>x.active.slot='?',x=>x.active.version='<a>',x=>x.previous.commit='a',
 x=>x.history[0].seconds=-1,x=>x.history[0].status='success',x=>x.history[0].time='?',
 x=>x.active.postings=-1,x=>x.history.length=40,x=>x.active=null,x=>x.format='other'
]){
 const report=desk.example()
 mutate(report)
 assert.throws(()=>desk.validate(report))
}
const sample=desk.example()
assert.match(desk.cards(sample,'live'),new RegExp('rollback --expected '+sample.active.slot))
assert.doesNotMatch(desk.cards(sample,'report'),new RegExp('rollback --expected '+sample.active.slot))
assert.match(desk.cards(sample,'report'),/rollback --expected CURRENT_SLOT/)
sample.previous.schema='another_revision'
assert.match(desk.cards(sample,'live'),/Review required/)
assert.doesNotMatch(desk.cards(sample,'live'),/rollback --expected/)
sample.history[1].reason='<img src=x onerror=boom()>'
const failure=desk.timeline(desk.validate(sample).history,'failed')
assert.match(failure,/&lt;img/)
assert.doesNotMatch(failure,/<img|API and ledger/)
assert.match(desk.cards(null,'source'),/No staged release/)
desk.start().then(()=>{
 assert.match(node.innerHTML,/Selected release/)
 assert.match(node.innerHTML,/Fictional example/)
 assert.match(node.innerHTML,/Deployment history/)
 console.log('Deployment dashboard tests passed')
}).catch(e=>{console.error(e);process.exitCode=1})
