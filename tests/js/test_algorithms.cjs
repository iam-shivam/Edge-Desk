'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')
const read=file=>fs.readFileSync(path.join(__dirname,'../..',file),'utf8')
const D=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0])
const nodes={}
const $=id=>id==='al-ticket'?null:(nodes[id]??={isConnected:true,querySelector:()=>null})
let download
const ctx=vm.createContext({D,$,tab:39,clearTimeout,setTimeout,esc:String,n:String,box:(title,body)=>title+body,
 table:(_,rows)=>JSON.stringify(rows),notice:String,
 ops:{live:()=>false,cash:v=>String(v),nav:()=>'',opt:()=>'',badge:String,preview:()=>'sample',
 request:()=>{throw Error('No requests allowed in offline mode')},
 save:(file,text)=>{download={file,text}}}})
vm.runInContext(read('frontend/js/algorithms.js')+';this.desk=algorithmDesk',ctx)
const click=algo=>nodes['ops-40'].onclick({target:{closest:()=>({dataset:{algo}})},stopPropagation(){}})
;(async()=>{
 await ctx.desk.start()
 assert.match(nodes['al-report'].innerHTML,/Child timeline/)
 assert.match(nodes['al-report'].innerHTML,/Transaction costs/)
 assert.doesNotMatch(nodes['ops-39'].innerHTML,/Start paper order/)
 assert.doesNotMatch(nodes['al-report'].innerHTML,/NaN|undefined/)
 ctx.tab=40
 await ctx.desk.start()
 assert.match(nodes['al-report'].innerHTML,/Immediate/)
 click('choose-POV')
 assert.match(nodes['al-report'].innerHTML,/POV breakdown/)
 click('export')
 assert.equal(download.file,'benchmark-RELIANCE.csv')
 assert.equal(download.text.split('\r\n').length,7)
 assert.match(download.text,/shortfall_paise/)
 assert.doesNotMatch(download.text,/NaN|undefined/)
 ctx.desk.stop()
 console.log('Offline parent timeline, benchmark selection and six-method CSV passed')
})().catch(e=>{console.error(e);process.exitCode=1})
