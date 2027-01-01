'use strict'
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs'),vm=require('node:vm')
const read=p=>fs.readFileSync(path.resolve(__dirname,'../..',p),'utf8')
const r=JSON.parse(read('Sample.html').split('window.SNAPSHOT=')[1].split(';</script>')[0]).lifecycleExample
const esc=v=>String(v).replaceAll('<','&lt;').replaceAll('>','&gt;')
const ctx=vm.createContext({esc,table:(h,rows)=>rows.flat().join(' '),
 ops:{badge:esc,nav:()=>'',cash:esc,pnl:esc,live:()=>false,request(){throw Error('Offline API access')}}})
vm.runInContext(read('frontend/js/lifecycle.js')+';this.desk=lifecycleDesk',ctx)
const markup=ctx.desk.markup
assert.equal(r.risk.market,400000)
assert.equal(r.settled.INFY,20)
assert.equal(r.outstanding.INFY,20)
assert.match(markup(r,false),/50%/)
assert.match(markup(r,false),/<progress value="50" max="100" aria-label="INFY delivered"/)
assert.doesNotMatch(markup({...r,checks:{Checkpoint:false}},true,'recovery'),/review-interrupt/)
assert.match(markup(r,false,'timeline','P000001'),/Batch 1 · PARTIAL/)
assert.doesNotMatch(markup(r,false,'timeline','UNKNOWN'),/Batch 1/)
assert.doesNotMatch(markup(r,false,'recovery'),/data-lc="review-/)
assert.match(markup(r,true,'recovery'),/review-interrupt/)
assert.match(markup({...r,phase:'PAUSED',fault:'paused'},true,'recovery'),/review-resume/)
assert.match(markup(r,true,'recovery','',{action:'rebuild'}),/Confirm simulation/)
assert.doesNotMatch(markup({...r,error:'<script>bad</script>'},true),/<script>/)
assert.doesNotMatch(markup({...r,timeline:[{...r.timeline[0],label:'<script>bad</script>'}]},false,'timeline'),/<script>/)
console.log('Lifecycle view, filter, offline restrictions, acknowledgement controls and escaping passed')
