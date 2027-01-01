'use strict'
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs'),vm=require('node:vm')
const read=p=>fs.readFileSync(path.resolve(__dirname,'../..',p),'utf8')
const r=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0]).accountingExample
const esc=v=>String(v).replaceAll('<','&lt;').replaceAll('>','&gt;')
const ctx=vm.createContext({esc,table:(h,rows)=>rows.flat().join(' '),
 ops:{badge:esc,nav:()=>'',cash:esc,pnl:esc,live:()=>false,request(){throw Error('Offline API access')}}})
vm.runInContext(read('frontend/js/accounting.js')+';this.desk=financialDesk',ctx)
const markup=ctx.desk.markup
assert.equal(r.original.totals.cost,400000)
assert.equal(r.revised.totals.cost,399800)
assert.equal(r.revised.outstanding.INR,200)
assert.match(markup(r,false),/E000001/)
assert.doesNotMatch(markup(r,false),/data-fin="review"/)
assert.match(markup(r,false,'saved'),/saved-2026-12-21/)
assert.match(markup(r,false,'checks'),/Delivery receipts/)
assert.match(markup({...r,closes:[]},true),/data-fin="review"/)
assert.match(markup({...r,closes:[]},true,'compare',true),/Confirm close/)
assert.doesNotMatch(markup({...r,status:'PENDING',closes:[]},true),/data-fin="review"/)
const damaged=markup({...r,status:'BLOCKED',checks:{boundaries:false}},true)
assert.match(damaged,/Verify the financial history/)
assert.doesNotMatch(damaged,/399800|Confirm close|fi-query/)
assert.doesNotMatch(markup({...r,changes:[{...r.changes[0],root:'<script>x</script>'}]},false),/<script>/)
console.log('Accounting comparison, evidence checks, offline controls, failure state and escaping passed')
