'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path')
const src=fs.readFileSync(path.resolve(__dirname,'../../frontend/js/fix.js'),'utf8')
const esc=v=>String(v).replaceAll('<','&lt;').replaceAll('>','&gt;')
const node={classList:{add(){}},isConnected:true,addEventListener(){}}
const ctx=vm.createContext({$:()=>node,esc,table:()=>'',ops:{live:()=>false,badge:String,cash:v=>String(v),
 request(){throw Error('Unexpected HTTP request from static preview')}}})
vm.runInContext(src+';this.desk=fixDesk',ctx)
const d=ctx.desk
assert.deepEqual(Array.from(d.frames,f=>f.summary.reserved),[0,600000,500000,0,0,0])
assert.deepEqual(Array.from(d.frames,f=>f.orders[0]?.filled||0),[0,40,50,50,50,40])
const end=d.frames[3]
assert.deepEqual(Array.from(d.frames,f=>f.reconciliation.matched),[0,1,2,2,3,4])
assert.equal(d.frames[4].summary.available,9500050)
assert.equal(d.frames[5].summary.available,9600000)
assert.equal(d.frames[5].drop_copy.active,1)
assert.match(d.riskBoard(end,end.risk),/Gross exposure/)
assert.match(d.lifecycle(end,true,null),/Trade lifecycle/)
assert.match(d.lastResult(d.frames[5])[0],/Trade bust/)
assert.equal(end.reconciliation.shares,50)
assert.equal(end.reconciliation.exceptions,0)
assert.equal(end.recovery.frames,end.trace.length)
assert.match(d.audit(end,true,null),/Simulate connection failure/)
assert.equal(end.orders[0].status,'CANCELLED')
assert.equal(end.summary.available,9500000)
const expected={IN:1,OUT:1}
for(const row of d.frames[5].trace){
 const msg=d.fields(row.wire)
 assert.equal(msg[8],'FIX.4.4')
 assert.equal(+msg[34],expected[row.direction]++)
 const wire=row.wire.replaceAll('|','\x01'),offset=wire.indexOf('\x0135=')+1
 assert.equal(+msg[9],wire.length-7-offset)
 assert.equal(+msg[10],Buffer.from(wire.slice(0,-7),'ascii').reduce((a,b)=>a+b,0)%256)
}
assert.match(d.lastResult(end)[0],/50 of 100 filled/)
const corrupt={wire:'35=8|58=<script>alert(1)<\/script>|',seq:9,direction:'OUT'}
assert.doesNotMatch(d.reader(corrupt),/<script>/)
assert.match(d.tape(end.trace,0),/Trade/)
d.start().then(()=>{
 assert.match(node.innerHTML,/Order walkthrough/)
 assert.match(node.innerHTML,/Execution reconciliation/)
 assert.match(node.innerHTML,/Risk monitor/)
 assert.doesNotMatch(node.innerHTML,/Apply risk mark|Preview impact/)
 assert.doesNotMatch(node.innerHTML,/Send paper buy|Run TCP test|Simulate connection failure/)
 console.log('FIX offline transcript, sequence, checksums and order lifecycle passed')
}).catch(e=>{console.error(e);process.exitCode=1})
