'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const read=file=>fs.readFileSync(path.join(__dirname,'../..',file),'utf8')
const D=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0])
const example=D.exchangeExample.routing
assert.deepEqual(example.frame.venues.map(v=>v.venue),['A','B','C'])
assert.equal(example.frame.routes[0].filled,12)
const nodes={}
const $=id=>nodes[id]??={isConnected:true,querySelectorAll:()=>[],querySelector:s=>s==='fieldset'?{}:null}
const ctx=vm.createContext({D,$,tab:41,clearTimeout,setTimeout,esc:String,n:String,
 box:(title,body)=>title+body,table:(_,rows)=>JSON.stringify(rows),notice:String,
 ops:{live:()=>false,cash:String,nav:()=>'',opt:()=>'',input:()=>'',badge:String,preview:()=>'sample',
 request:()=>{throw Error('Offline preview cannot make requests')}}})
vm.runInContext(read('frontend/js/routing.js')+';this.desk=routingDesk',ctx)
;(async()=>{
 await ctx.desk.start()
 assert.match(nodes['ops-41'].innerHTML,/Consolidated depth/)
 assert.doesNotMatch(nodes['ops-41'].innerHTML,/Route paper order/)
 assert.match(nodes['rt-report'].innerHTML,/FILLED/)
 assert.match(nodes['rt-preview-body'].innerHTML,/12 of 12/)
 assert.match(nodes['rt-playback'].innerHTML,/Venue A/)
 nodes['ops-41'].onchange({target:{id:'rt-replay-venue',value:'B',dataset:{}}})
 assert.match(nodes['rt-playback'].innerHTML,/Venue B/)
 for(const node of Object.values(nodes))assert.doesNotMatch(node.innerHTML||'',/undefined|NaN/)
 ctx.desk.stop()
 console.log('Offline consolidated book, allocations and independent venue playback passed')
})().catch(e=>{console.error(e);process.exitCode=1})
