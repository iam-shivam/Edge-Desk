'use strict'
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')

const src=fs.readFileSync(path.join(__dirname,'../../frontend/js/execution.js'),'utf8')
const sample=fs.readFileSync(path.join(__dirname,'../../Sample.html'),'utf8')
const data=JSON.parse(sample.split('window.SNAPSHOT=')[1].split(';</script>')[0])
assert(data.exchangeExample)
const nodes={}
const $=id=>nodes[id]??={isConnected:true,querySelectorAll:()=>[]}
let download
const ctx=vm.createContext({D:data,tab:37,$,clearTimeout,setTimeout,esc:String,n:String,
 table:(columns,rows)=>JSON.stringify(rows),notice:String,box:(t,b)=>t+b,accessDesk:{can:()=>false},
 ops:{nav:()=>'',live:()=>false,opt:()=>'',badge:String,preview:()=>'sample',
  save:(name,body)=>{download={name,body}},
  request:()=>{throw Error('Offline example attempted a request')}}})
vm.runInContext(src+';this.ui=executionDesk',ctx)
ctx.ui.start()
assert.match(nodes['xr-position'].textContent,/Event 12 of 12/)
const click=(view,key)=>nodes['ops-'+view].onclick({target:{closest:()=>({dataset:{xr:key}})},stopPropagation(){}})
click(37,'first')
assert.match(nodes['xr-position'].textContent,/Event 1 of 12/)
click(37,'next')
assert.match(nodes['xr-position'].textContent,/Event 2 of 12/)
click(37,'at-8')
assert.match(nodes['xr-position'].textContent,/Event 8 of 12/)
assert(!nodes['ops-37'].innerHTML.includes('Run isolated'))
ctx.tab=38
ctx.ui.start()
assert.match(nodes['ops-38'].innerHTML,/Implementation shortfall/)
assert.match(nodes['xr-detail'].innerHTML,/Order #4/)
click(38,'order-1')
assert.match(nodes['xr-detail'].innerHTML,/Order #1/)
click(38,'export')
assert.equal(download.name,'execution-RELIANCE.csv')
const lines=download.body.split('\r\n')
assert.equal(lines.length,5)
assert(lines.every(row=>row.split(',').length===19))
assert.equal(Number(lines[1].split(',')[18]),data.exchangeExample.quality.rows[0].shortfall2/200)
ctx.ui.stop()
console.log('Exchange playback, selection and cost CSV passed')
