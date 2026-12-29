'use strict'
const fs=require('node:fs'),assert=require('node:assert/strict'),vm=require('node:vm'),path=require('node:path')
const read=f=>fs.readFileSync(path.join(__dirname,'../..',f),'utf8')
const D=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0])
const nodes={},$=id=>id==='an-form'?null:(nodes[id]??={isConnected:true,value:id==='an-range'?'64':''})
const ctx=vm.createContext({D,tab:44,$,esc:String,n:String,setTimeout,clearTimeout,box:(t,x)=>t+x,notice:String,
 table:(headers,rows)=>JSON.stringify(rows),accessDesk:{team:()=>false},
 ops:{input:()=>'',opt:()=>'',nav:()=>'',live:()=>false,preview:()=>'',badge:String,
 request:()=>{throw Error('Offline mode cannot fetch protected data')}}})
vm.runInContext(read('frontend/js/anomaly.js')+';this.desk=anomalyDesk',ctx)
;(async()=>{
 await ctx.desk.start()
 assert.match(nodes['an-plot'].innerHTML,/Order anomaly scores/)
 assert.match(nodes['an-graph'].innerHTML,/Order transitions/)
 assert.match(nodes['an-compare'].innerHTML,/Independent size check/)
 assert.doesNotMatch(nodes['an-approval'].innerHTML,/Propose change/)
 const prior=nodes['an-compare'].innerHTML
 nodes['an-range'].value='72'
 nodes['an-range'].oninput()
 assert.notEqual(nodes['an-compare'].innerHTML,prior)
 assert.equal(D.exchangeExample.intelligence.model.active.config.cutoff,64)
 const signal=D.exchangeExample.intelligence.inbox.items.find(i=>i.rule==='ANOMALY')
 assert.match(ctx.desk.explain(signal.evidence.explanation),/Why this score/)
 ctx.desk.stop()
 console.log('Offline anomaly evidence, model validation and isolated threshold preview passed')
})().catch(e=>{console.error(e);process.exitCode=1})
