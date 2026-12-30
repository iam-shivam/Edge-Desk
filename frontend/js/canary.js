'use strict'
// Browser reports are evidence only. No remote execution or promotion endpoint.
const canaryDesk=(()=>{
 const {view,live,request,cash,nav,badge,save}=ops
 const weights=[0,10,50,100]
 const labels=['Shadow','First orders','Half traffic','Full traffic']
 const reasons={clean:'All four stages passed.',financial:'The releases returned different financial results.',
  baseline:'The baseline failed an independent check.',candidate:'The candidate failed an independent check.',
  latency:'The candidate exceeded its latency budget.',unavailable:'A package, worker or audit was unavailable.',
  switch:'The release manager refused the switch. Check the active slot and recovery state.'}
 const fields='cash reserved equity realized unrealized positions orders ledger accepted replayed revision order_id receipt summary ok fills postings brokerage fees net_cash executions charge_lines p95 p99'.split(' ')
 const money='cash reserved equity realized unrealized brokerage fees net_cash'.split(' ')
 const targets={p95_ms:250,p99_ms:1000,p95_factor:3,p99_factor:4}
 const ms=v=>n(v,2)+' ms'
 const maxTime=(s,k)=>Math.max(targets[k+'_ms'],s.baseline[k]*targets[k+'_factor'])
 const over=s=>['p95','p99'].find(k=>s.candidate[k]>maxTime(s,k))
 const check=ok=>{if(!ok)throw Error('Choose a complete Edge Desk canary report.')}
 const hex=(value,len)=>typeof value==='string'&&value.length===len&&/^[0-9a-f]+$/.test(value)
 const shape=(x,keys)=>x&&typeof x==='object'&&!Array.isArray(x)&&Object.keys(x).sort().join(' ')===keys.split(' ').sort().join(' ')
 function validate(d){
  check(shape(d,'format time baseline candidate budget decision reason applied slot difference stages traffic')&&
   d.format==='edge-canary-1'&&typeof d.time==='string'&&Number.isFinite(Date.parse(d.time))&&/(Z|[+-]\d\d:\d\d)$/.test(d.time))
  for(const r of [d.baseline,d.candidate])check(shape(r,'commit sha256')&&hex(r.commit,40)&&hex(r.sha256,64))
  check(d.candidate.commit!==d.baseline.commit&&d.candidate.sha256!==d.baseline.sha256&&
   shape(d.budget,'p95_ms p95_factor p99_ms p99_factor')&&Object.keys(targets).every(k=>d.budget[k]===targets[k]))
  check(Object.hasOwn(reasons,d.reason)&&typeof d.reason==='string'&&
   d.decision===(d.reason==='clean'?'PROMOTE':['financial','candidate','latency'].includes(d.reason)?'ROLLBACK':'HOLD')&&
   d.traffic===(d.decision==='PROMOTE'?100:0)&&typeof d.applied==='boolean'&&
   (d.slot===null||hex(d.slot,32))&&(!d.applied||d.decision==='PROMOTE'&&d.slot!==null)&&
   (d.reason!=='switch'||d.slot!==null)&&Array.isArray(d.stages)&&d.stages.length>=1&&d.stages.length<=4)
  d.stages.forEach((s,i)=>{
   check(shape(s,'weight primary checked status baseline candidate audit')&&s.weight===weights[i]&&
    Number.isInteger(s.checked)&&s.checked>=0&&s.checked<=20&&
    s.primary===Array.from({length:s.checked},(_,j)=>(j+9)%10<s.weight/10).filter(Boolean).length)
   for(const stats of [s.baseline,s.candidate])check(shape(stats,'p95 p99')&&[stats.p95,stats.p99].every(v=>Number.isFinite(v)&&v>=0&&v<=1000000)&&stats.p95<=stats.p99)
   const a=s.audit
   if(a!==null)check(shape(a,'cash realized fills postings brokerage fees')&&Object.values(a).every(v=>Number.isSafeInteger(v)&&Math.abs(v)<=1e12)&&
    s.checked===20&&a.fills===(i+1)*8&&a.postings===1+(i+1)*20&&a.brokerage>0&&a.brokerage<=a.fees&&a.realized===-600*(i+1)&&a.cash===10000000+a.realized)
   if(s.status==='passed')check(a&&!over(s))
   else check(s.status==='failed'&&i===d.stages.length-1)
  })
  const last=d.stages.at(-1),passed=last.status==='passed'
  check(passed===['clean','switch'].includes(d.reason)&&(!passed||d.stages.length===4))
  const delta=d.difference
  if(['financial','latency'].includes(d.reason)){
   check(shape(delta,'field baseline candidate')&&fields.includes(delta.field)&&delta.baseline!==delta.candidate&&
    [delta.baseline,delta.candidate].every(v=>v===null||typeof v==='boolean'||hex(v,64)||Number.isFinite(v)&&Math.abs(v)<=1e12))
   if(d.reason==='latency')check(last.audit&&over(last)===delta.field&&['baseline','candidate'].every(k=>last[k][delta.field]===delta[k]))
  }else check(delta===null)
  return d
 }
 function example(kind='clean'){
  const id=c=>({commit:c.repeat(40),sha256:c.repeat(64)})
  const stages=weights.map((weight,i)=>({weight,checked:20,primary:weight/5,status:'passed',
   baseline:{p95:[12,16,23,26][i],p99:[19,25,31,40][i]},candidate:{p95:[11,15,19,22][i],p99:[15,22,26,32][i]},
   audit:{cash:10000000-(i+1)*600,realized:-(i+1)*600,fills:8*(i+1),postings:1+20*(i+1),
    brokerage:[362,724,1090,1456][i],fees:[690,1280,1978,2573][i]}}))
  const d={format:'edge-canary-1',time:'2025-02-14T11:12:00+05:30',baseline:id('a'),candidate:id('b'),budget:{...targets},
   stages,applied:false,slot:null,traffic:100,decision:'PROMOTE',reason:kind,difference:null}
  if(kind!=='clean'){
   stages.length=3
   const s=stages[2]
   s.status='failed';d.traffic=0;d.decision='ROLLBACK'
   if(kind==='financial'){
    d.difference={field:'cash',baseline:9998800,candidate:9998799}
    Object.assign(s,{checked:2,primary:1,audit:null})
   }else if(kind==='latency'){
    s.candidate={p95:325,p99:402}
    d.difference={field:'p95',baseline:23,candidate:325}
   }else{d.decision='HOLD';Object.assign(s,{checked:0,primary:0,audit:null,baseline:{p95:0,p99:0},candidate:{p95:0,p99:0}})}
  }
  return validate(d)
 }
 const button=(k,title,selected)=>`<button type="button" data-cn="${k}"${selected===undefined?'':' aria-pressed="'+selected+'"'}>${title}</button>`
 const val=(k,v)=>v===null?'—':money.includes(k)?cash(v):['p95','p99'].includes(k)?ms(v):esc(String(v))
 const box=(name,value)=>`<div><small>${name}</small><strong>${value}</strong></div>`
 function outcome(d){
  const ok=d.decision==='PROMOTE',diff=d.difference,count=d.stages.reduce((a,s)=>a+s.checked,0)
  const outcome=ok?(d.applied?'Candidate activated':'Ready to promote'):d.decision==='ROLLBACK'?'Return to baseline':'Hold release'
  const note=ok?(d.applied?'The managed paper slot changed.':'No installation requested.'): 'Candidate traffic returns to zero. The active release stays selected.'
  return `<section class="cn-hero ${ok?'go':d.decision==='HOLD'?'hold':'stop'}">
   <div><small>Release decision · ${d.decision}</small><h2>${outcome}</h2>
   <p>${reasons[d.reason]} ${note}</p><code>${d.baseline.commit.slice(0,10)} → ${d.candidate.commit.slice(0,10)}</code></div>
   <div class="cn-counts">${box('Paired requests',count+' / 80')}${box('Stages passed',d.stages.filter(s=>s.status==='passed').length+' / 4')}
    ${box('Paper traffic',d.traffic+'%')}</div>
   </section>
   ${diff?`<section class="cn-diff"><div><small>First difference · request ${count}</small><h3>${esc(diff.field.replaceAll('_',' '))}</h3></div>
    ${box('Baseline',val(diff.field,diff.baseline))}${box('Candidate',val(diff.field,diff.candidate))}</section>`:''}`
 }
 const bar=p=>`<svg class="cn-meter" aria-hidden="true" viewBox="0 0 100 6" preserveAspectRatio="none"><rect width="${p}" height="6"/></svg>`
 function progress(d,index){
  return `<section><div class="row"><h2>Traffic rollout</h2><small>Choose a stage to inspect receipts and latency</small></div>
   <div class="cn-track">${weights.map((w,i)=>{
    const s=d.stages[i]
    return `<button type="button" data-stage="${i}" aria-pressed="${i===index}" ${s?'':'disabled'}>
      <span>${labels[i]} ${badge(s?s.status:'Not run',!s?'':s.status==='passed'?'ok':'bad')}</span><b>${w}%</b>
      ${bar(w)}<small>${s?s.primary+' of '+s.checked+' led by candidate':'Stopped before this stage'}</small></button>`
   }).join('')}</div>
   <small>Both versions receive every simulated request. The percentage selects which version answers first.</small></section>`
 }
 function inspect(s){
  const a=s.audit
  const peak=Math.max(1,s.candidate.p99,s.baseline.p99)
  const bars=['p95','p99'].map(k=>`<div class="cn-chart"><div class="row"><b>${k.toUpperCase()}</b><small>Limit ${ms(maxTime(s,k))}</small></div>
   ${['baseline','candidate'].map(side=>`<div class="cn-bar ${side}"><small>${side}</small>${bar(100*s[side][k]/peak)}<code>${ms(s[side][k])}</code></div>`).join('')}</div>`).join('')
  return `<div class="cn-detail"><section><div class="row"><h2>Financial audit</h2>${badge(a?'Matched':'Incomplete',a?'ok':'due')}</div>
    ${a?`<div class="cn-audit">${box('Cash',cash(a.cash))}${box('Realized P&amp;L',cash(a.realized))}${box('Fills',a.fills)}${box('Ledger postings',a.postings)}
     ${box('Brokerage',cash(a.brokerage))}${box('Total fees',cash(a.fees))}</div>
     <small>Cumulative through ${s.weight}% · gross cash and P&amp;L. Estimated fees include brokerage.</small>`:
     '<p>The comparison stopped before this stage produced a matched settlement audit.</p>'}
   </section><section><div class="row"><h2>Command latency</h2><small>${s.weight}% stage · ${s.checked} pairs</small></div>
    ${s.checked?bars:'<p>No complete timing samples.</p>'}<small>Store calls only. P99 uses the slowest call in a 20-request stage.</small></section></div>`
 }
 function guide(d){
  return `<section><details><summary>How to run the comparison</summary>
   <p>In a committed Git checkout, install the paper dependencies. Run the command below to compare HEAD with the pinned 3K.2 release. Refresh the source desk or open local/canary.json.</p>
   <code>python -B deploy/canary.py</code>
   <p>One financial difference or a latency breach stops the rollout. Missing evidence puts the release on hold. Only the local CLI can switch a stopped paper instance.</p></details>
   ${d?`<details><summary>Release evidence</summary><p>${esc(new Date(d.time).toLocaleString('en-GB',{timeZone:'Asia/Kolkata'}))} IST</p>
    ${['baseline','candidate'].map(side=>`<p>${side==='baseline'?'Baseline':'Candidate'} · ${d[side].commit}</p><code>SHA-256 ${d[side].sha256}</code>`).join('')}</details>`:''}</section>`
 }
 async function start(){
  const el=$('ops-47')
  el.classList.add('cn')
  let data=null,source='local',index=0,seq=0
  function render(message=''){
   if(!el.isConnected)return
   const sample=source==='sample'
   el.innerHTML=`<div class="row ops-top">${badge(sample?'Fictional example':source==='file'?'Imported report':'Local evidence',sample?'due':'')}
    <div class="cn-tools">${nav(46,'Deployments')}${nav(48,'Release security')}${button('open','Open report')}${data&&source==='local'?button('save','Export report'):''}
     ${!sample?button('sample','Try examples'):''}${live()?button('refresh','Refresh'):''}</div></div>
    <input id="cn-file" type="file" accept=".json,application/json" hidden>
    <div role="alert">${esc(message)}</div>
    ${sample?`<div class="cn-tools cn-examples"><small>Test scenario</small>${[['clean','Clean run'],['financial','₹0.01 drift'],['latency','Slow candidate'],['unavailable','Worker offline']].map(([k,v])=>button(k,v,data.reason===k)).join('')}</div>`:''}
    ${source==='file'?'<p>Local file view. Opening a report cannot change the active release.</p>':''}
    ${data?outcome(data)+progress(data,index)+inspect(data.stages[index]):'<section><h2>No current comparison</h2><p>Run the local comparison or open a paper-canary report from CI.</p></section>'}
    ${guide(data)}`
  }
  async function load(file,kind){
   const id=++seq
   let next,mode,message=''
   try{
    if(kind){next=example(kind);mode='sample'}
    else if(file){
     if(file.size>65536)throw Error('Report exceeds 64 KiB.')
     next=validate(JSON.parse(await file.text()));mode='file'
    }else{
     const record=await request('/api/v1/ops/canary')
     next=record.report===null?null:validate(record.report);mode='local'
     if(record.stale)message='The saved comparison belongs to another release slot.'
    }
    if(id!==seq)return
    data=next;source=mode;index=(data?.stages.length||1)-1;render(message)
   }catch(e){
    if(id!==seq)return
    if(!file){data=null;source='local'}
    render(e instanceof SyntaxError?'Invalid JSON report.':e.message)
   }
  }
  el.addEventListener('click',e=>{
   const b=e.target.closest('button')
   if(!b)return
   if(b.dataset.stage!==undefined&&data?.stages[+b.dataset.stage]){index=+b.dataset.stage;render();return}
   const k=b.dataset.cn
   if(k==='open')el.querySelector('#cn-file').click()
   if(k==='save'&&source==='local'&&data)save('canary.json',JSON.stringify(data,null,2),'application/json')
   if(k==='refresh')load()
   if(k==='sample'||['clean','financial','latency','unavailable'].includes(k))load(null,k==='sample'?'clean':k)
  })
  el.addEventListener('change',e=>{if(e.target.id==='cn-file'&&e.target.files[0])load(e.target.files[0])})
  await load(null,live()?null:'clean')
 }
 return {view,start,example,validate,outcome,progress,inspect}
})()
