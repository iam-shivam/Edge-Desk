'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path')
const src=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/governance.js'),'utf8')
const node={classList:{add(){}},isConnected:true,addEventListener(){}}
const esc=v=>String(v).replaceAll('<','&lt;').replaceAll('>','&gt;')
const ctx=vm.createContext({$:()=>node,esc,ops:{live:()=>false,badge:String,nav:String,
 request(){throw Error('Offline preview issued a request')}}})
vm.runInContext(src+';this.desk=governanceDesk',ctx)
const desk=ctx.desk
for(const change of [
 d=>d.builder=d.reviewer,d=>d.items[0].scanned=false,d=>d.items[0].status='active',
 d=>d.items[0].version='<img>',d=>d.items[0].id='/',d=>d.items[0].packages[0].sha256='no',
 d=>d.items[0].expires=-1,d=>d.items.push(d.items[0]),d=>d.items[0].expected='?',
 d=>d.items[2].decision.choice='reject',d=>d.items[1].decision.request=d.items[0].id
]){
 const example=desk.sample()
 change(example)
 assert.throws(()=>desk.validate(example))
}
const data=desk.sample(),r=data.items[0]
assert.match(desk.packages(r,'CRYPT'),/cryptography/)
assert.doesNotMatch(desk.packages(r,'CRYPT'),/uvicorn/)
assert.doesNotMatch(desk.board(data,r,false,null),/Select signed decision/)
assert.match(desk.board(data,r,true,null),/Select signed decision/)
const signed={payload:{type:'edge-release-review-1',request:r.id,evidence:r.evidence,
 choice:'approve',decided:r.issued+1,note:'<script>alert()</script>'},signature:'f'.repeat(128)}
assert.doesNotMatch(desk.board(data,r,true,desk.parseSigned(signed,r)),/<script>/)
assert.throws(()=>desk.parseSigned({...signed,secret:'no'},r))
assert.throws(()=>desk.parseSigned({...signed,signature:'x'},r))
assert.throws(()=>desk.parseSigned(signed,data.items[1]))
desk.start().then(async()=>{
 assert.match(node.innerHTML,/Review queue/)
 assert.match(node.innerHTML,/Fictional example/)
 assert.doesNotMatch(node.innerHTML,/Record approval|Select signed decision/)
 const handlers={},calls=[]
 node.addEventListener=(event,fn)=>{handlers[event]=fn}
 node.querySelectorAll=()=>[]
 const online=vm.createContext({$:()=>node,esc,ops:{live:()=>true,badge:String,nav:String,
  async request(url,body,csrf){
   calls.push([url,body,csrf])
   if(body){r.decision=body.payload;r.status='approved'}
   return {report:data,can_review:true,csrf:'local-token'}
  }}})
 vm.runInContext(src+';this.desk=governanceDesk',online)
 await online.desk.start()
 await handlers.change({target:{id:'gv-decision',files:[{size:700,async text(){return JSON.stringify(signed)}}]}})
 assert.match(node.innerHTML,/Record approval/)
 await handlers.click({target:{closest:()=>({dataset:{gv:'submit'}})}})
 const base='/api/v1/ops/governance'
 assert.deepEqual(calls.map(c=>c[0]),[base,base+'/decision',base])
 assert.equal(calls[1][2],'local-token')
 assert.equal(JSON.stringify(calls[1][1]),JSON.stringify(signed))
 assert.match(node.innerHTML,/Approved/)
 console.log('Release governance, review scope and import validation passed')
}).catch(e=>{console.error(e);process.exitCode=1})
