'use strict'
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm')
const read=file=>fs.readFileSync(path.join(__dirname,'../..',file),'utf8')
const D=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0])
const nodes={},$=id=>id==='iq-review'?null:(nodes[id]??={isConnected:true,elements:{side:{}},querySelector:()=>null})
const ctx=vm.createContext({D,$,tab:42,clearTimeout,setTimeout,esc:String,n:String,box:(t,b)=>t+b,
 notice:String,table:(_,rows)=>JSON.stringify(rows),accessDesk:{can:()=>true},
 ops:{live:()=>false,cash:String,nav:()=>'',opt:()=>'',input:()=>'',badge:String,preview:()=>'sample',
 request:()=>{throw Error('Offline preview cannot make requests')}}})
vm.runInContext(read('frontend/js/intelligence.js')+';this.desk=intelligenceDesk',ctx)
;(async()=>{
 await ctx.desk.start()
 assert.match(nodes['ops-42'].innerHTML,/Liquidity by venue/)
 assert.match(nodes['iq-results'].innerHTML,/ADAPTIVE/)
 assert.match(nodes['iq-trace'].innerHTML,/cumulative fills/)
 assert.doesNotMatch(nodes['ops-42'].innerHTML,/Compare schedules/)
 ctx.tab=43
 await ctx.desk.start()
 assert.match(nodes['iq-list'].innerHTML,/Execution size spike/)
 assert.match(nodes['iq-detail'].innerHTML,/Blocked self-cross/)
 assert.doesNotMatch(nodes['iq-detail'].innerHTML,/Save review/)
 ctx.desk.stop()
 console.log('Offline stress experiment and surveillance evidence passed')
})().catch(e=>{console.error(e);process.exitCode=1})
