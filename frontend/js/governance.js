'use strict'
// Importing an example or report never grants approval. Private keys stay with CLI operators.
const governanceDesk=(()=>{
 const {view,live,nav,save,request,badge}=ops
 const api='/api/v1/ops/governance'
 const states=['pending','approved','rejected','active','expired','stale']
 const color=s=>['active','approved'].includes(s)?'ok':s==='rejected'?'bad':'due'
 const hex=(v,n=64)=>typeof v==='string'&&v.length===n&&/^[a-f0-9]+$/.test(v)
 const stamp=v=>Number.isSafeInteger(v)&&v>0&&v<1e11
 const date=v=>esc(new Date(v*1000).toLocaleString('en-GB',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata'}))+' IST'
 const button=(k,t)=>`<button type="button" data-gv="${k}">${t}</button>`
 const check=ok=>{if(!ok)throw Error('Invalid release security report or signed decision.')}
 function decision(d,r){
  check(d?.type==='edge-release-review-1'&&d.request===r.id&&d.evidence===r.evidence&&
    ['approve','reject'].includes(d.choice)&&typeof d.note==='string'&&d.note.trim().length>=4&&
    d.note.length<=240&&stamp(d.decided)&&d.decided>=r.issued&&d.decided<r.expires)
 }
 function validate(data){
  check(data?.configured===true&&data.format==='edge-governance-1'&&data.environment==='paper-staging'&&
    typeof data.require_scan==='boolean'&&[data.builder,data.reviewer,data.policy].every(v=>hex(v))&&
    data.builder!==data.reviewer&&Array.isArray(data.items)&&data.items.length<=20)
  const ids=new Set()
  for(const r of data.items){
   check(r&&hex(r.id,32)&&!ids.has(r.id)&&states.includes(r.status)&&['deploy','rollback'].includes(r.action)&&
    hex(r.commit,40)&&[r.sha256,r.lock,r.sbom,r.evidence].every(v=>hex(v))&&
    (r.expected==='empty'||hex(r.expected,32))&&typeof r.version==='string'&&/^[a-zA-Z0-9][\w.-]{0,47}$/.test(r.version)&&
    stamp(r.issued)&&stamp(r.expires)&&r.expires-r.issued===86400&&typeof r.scanned==='boolean'&&
    (!data.require_scan||r.scanned)&&r.canary==='PROMOTE'&&Number.isSafeInteger(r.files)&&r.files>0&&r.files<=1500&&
    Array.isArray(r.packages)&&r.packages.length>0&&r.packages.length<=400)
   ids.add(r.id)
   check(new Set(r.packages.map(p=>p?.name)).size===r.packages.length)
   for(const p of r.packages)check(p&&typeof p.name==='string'&&/^[a-z0-9-]{1,100}$/.test(p.name)&&
    typeof p.version==='string'&&/^[a-zA-Z0-9._+!-]{1,80}$/.test(p.version)&&typeof p.direct==='boolean'&&hex(p.sha256))
   if(r.decision!==null)decision(r.decision,r)
   if(['approved','active'].includes(r.status))check(r.decision?.choice==='approve')
   if(r.status==='rejected')check(r.decision?.choice==='reject')
   if(r.status==='pending')check(r.decision===null)
  }
  return data
 }
 function parseSigned(value,r){
  check(r?.status==='pending'&&value&&hex(value.signature,128)&&Object.keys(value).length===2)
  decision(value.payload,r)
  check(Object.keys(value.payload).length===6)
  return value
 }
 function sample(){
  const packages=['fastapi','cryptography','sqlalchemy','uvicorn','starlette','pydantic-core','pycparser','cffi'].map((name,i)=>({
    name,version:['0.168.4','51.0.1','2.0.59','0.58.0','1.11.2','2.50.5','3.0.0','2.1.1'][i],direct:i<4,sha256:String(i).repeat(64)}))
  const example=(v,c,status,issued)=>{
   const id=c.repeat(32),evidence=c.repeat(64)
   return {id,status,action:'deploy',version:v,commit:c.repeat(40),issued,expires:issued+86400,
    expected:'d'.repeat(32),sha256:evidence,evidence,sbom:'e'.repeat(64),lock:'f'.repeat(64),
    packages,files:212,scanned:true,canary:'PROMOTE',decision:status==='pending'?null:{
     type:'edge-release-review-1',request:id,evidence,choice:status==='rejected'?'reject':'approve',
     decided:issued+1600,note:status==='rejected'?'Retry after the maintenance window.':'Checked the ledger and reviewed the package list.'}}
  }
  return validate({configured:true,format:'edge-governance-1',environment:'paper-staging',require_scan:true,
   builder:'1'.repeat(64),reviewer:'2'.repeat(64),policy:'3'.repeat(64),
   items:[example('paper-1.5.0','a','pending',1739512800),example('paper-1.4.9','b','rejected',1739426400),example('paper-1.4.8','d','active',1739340000)]})
 }
 const info=(k,v)=>`<div><small>${k}</small><strong>${v}</strong></div>`
 function detail(r,canReview,attached){
  const signed=r.decision
  return `<section class="gv-current">
   <div class="row"><small>${r.action==='rollback'?'Rollback request':'Deployment request'}</small>${badge(r.status,color(r.status))}</div>
   <h2>${esc(r.version)}</h2><code>${r.commit.slice(0,12)}</code> · ${date(r.issued)}
   <div class="gv-checks">${info('Builder','Signed') }${info('Canary','Passed') }${info('Audit',r.scanned?'Clean':'Unscanned') }${info('Reviewer',signed?(signed.choice==='approve'?'Approved':'Rejected'):'Waiting')}</div>
   ${signed?`<div class="gv-note">${esc(signed.note)}<small>Reviewer signed · ${date(signed.decided)}</small></div>`:
    `<p>Review deadline · ${date(r.expires)}</p>`}
   ${canReview&&r.status==='pending'?`<div class="gv-note"><strong>Independent review</strong>
    <p>Check the package and evidence below. Sign your decision with the reviewer CLI. Select only the signed JSON file.</p>
    ${attached?`<p>${badge(attached.payload.choice,attached.payload.choice==='approve'?'ok':'bad')} ${esc(attached.payload.note)}</p>
      ${button('submit','Record '+(attached.payload.choice==='approve'?'approval':'rejection'))} ${button('clear','Cancel')}`:button('attach','Select signed decision')}
    <small>Recording a decision does not start a deployment.</small></div>`:''}
   <details><summary>Request and artifact fingerprints</summary>
   ${[['Request ID',r.id],['Expected slot',r.expected],['Git revision',r.commit],['Release ZIP',r.sha256],['Evidence',r.evidence],
      ['CycloneDX SBOM',r.sbom],['Dependency lock',r.lock]].map(([k,v])=>`<small>${k}</small><code>${v}</code>`).join('')}</details></section>`
 }
 function packages(r,query=''){
  const rows=r.packages.filter(p=>p.name.includes(query.toLowerCase().trim()))
  return rows.map(p=>`<div class="gv-pkg"><strong>${esc(p.name)}</strong><span>${esc(p.version)}</span>
    <small>${p.direct?'Direct':'Transitive'}</small><code title="${p.sha256}">${p.sha256.slice(0,12)}</code></div>`).join('')||'<p>No matching packages.</p>'
 }
 function board(data,r,canReview,attached){
  const total=r.packages.length, direct=r.packages.filter(p=>p.direct).length
  return `<div class="gv-grid"><section><div class="row"><h2>Review queue</h2>${badge(data.items.length+' requests')}</div>
    ${data.items.map(item=>`<button type="button" class="gv-row" data-review="${item.id}" aria-pressed="${item.id===r.id}">
     <span><strong>${esc(item.version)}</strong><small>${item.action} · ${item.commit.slice(0,8)}</small></span>${badge(item.status,color(item.status))}</button>`).join('')}
    <small>Latest 20 requests · paper staging</small></section>${detail(r,canReview,attached)}</div>
    <section><div class="row"><div><h2>Software inventory</h2><small>CycloneDX 1.6 · ${r.files} files · ${direct} direct and ${total-direct} transitive packages</small></div>
      <input type="search" id="gv-search" placeholder="Find a package" aria-label="Find a package"></div>
     <div class="gv-pkg gv-head"><span>Package</span><span>Version</span><span>Scope</span><span>Wheel SHA-256</span></div>
     <div id="gv-packages">${packages(r)}</div></section>
    <section><details><summary>Trust policy and key fingerprints</summary>
     <p>${data.require_scan?'Dependency scan required':'Offline policy allows unscanned requests'} · 24-hour approval window</p>
     ${['policy','builder','reviewer'].map(k=>`<small>${k}</small><code>${data[k]}</code>`).join('')}</details></section>`
 }
 async function start(){
  const el=$('ops-48')
  el.classList.add('gv')
  let data=null, item=null, mode='local', csrf=null, pending=null, busy=false, seq=0
  function render(msg=''){
   if(!el.isConnected)return
   el.innerHTML=`<div class="row ops-top">${badge(mode==='sample'?'Fictional example':mode==='file'?'Imported snapshot':'Local release queue',mode==='local'?'ok':'due')}
    <div class="gv-tools">${nav(47,'Canary releases')}${nav(46,'Deployments')}${button('file','Open report')}
     ${data&&mode==='local'?button('export','Export report'):''}${mode!=='sample'?button('sample','Example'):''}${live()?button('load','Refresh'):''}</div></div>
    <input id="gv-report" type="file" accept=".json" hidden><input id="gv-decision" type="file" accept=".json" hidden>
    <div role="alert">${esc(msg)}</div>
    ${mode==='file'?'<p>Read-only snapshot. Signatures have not been verified in this browser.</p>':''}
    ${data&&!data.require_scan?'<p class="gv-warning">Offline policy · dependency audit may be missing.</p>':''}
    ${item?board(data,item,mode==='local'&&!!csrf,pending):'<section><h2>No release requests</h2><p>Set up a governed stage and submit a signed release from the CLI. Use the example to explore the review queue.</p></section>'}
    <section><details><summary>How to review a paper release</summary>
    <p>Run the inspection command in the trusted checkout. Confirm the ZIP, canary, inventory, expiry and expected slot before signing. Keep private keys off this page.</p>
    <code>python -B deploy/govern.py inspect --id ${mode==='local'&&item?item.id:'REQUEST_ID'}</code>
    <p>Use the review command to create a signed decision. Record it here or through the CLI. Only the local release manager can install an approved package.</p></details></section>`
   if(busy)el.querySelectorAll('button,input').forEach(b=>b.disabled=true)
  }
  async function load(which,file){
   const token=++seq
   pending=null;csrf=null
   try{
    let result,permission=null
    if(which==='sample')result=sample()
    else if(file){
     check(file.size<=2097152)
     result=validate(JSON.parse(await file.text()))
    }else{
     const r=await request(api)
     result=r.report.configured?validate(r.report):null
     permission=r.can_review?r.csrf:null
    }
    if(token!==seq)return
    data=result;mode=which;csrf=permission;item=data?.items[0]||null;render()
   }catch(e){if(token===seq){mode=which;data=item=null;render(e instanceof SyntaxError?'Invalid report file.':e.message)}}
  }
  el.addEventListener('click',async e=>{
   const b=e.target.closest('button')
   if(!b||busy)return
   const k=b.dataset.gv
   if(b.dataset.review){seq++;item=data.items.find(x=>x.id===b.dataset.review);pending=null;render()}
   if(k==='file')el.querySelector('#gv-report').click()
   if(k==='attach'&&csrf)el.querySelector('#gv-decision').click()
   if(k==='clear'){pending=null;render()}
   if(k==='sample')load('sample')
   if(k==='load')load('local')
   if(k==='export'&&mode==='local')save('governance.json',JSON.stringify(data,null,2),'application/json')
   if(k==='submit'&&pending&&mode==='local'&&csrf){
    busy=true;render()
    try{await request(api+'/decision',parseSigned(pending,item),csrf);busy=false;await load('local')}
    catch(e){busy=false;pending=null;render(e.message)}
   }
  })
  el.addEventListener('input',e=>{if(e.target.id==='gv-search')el.querySelector('#gv-packages').innerHTML=packages(item,e.target.value)})
  el.addEventListener('change',async e=>{
   const f=e.target.files?.[0]
   if(!f||busy)return
   if(e.target.id==='gv-report')load('file',f)
   if(e.target.id==='gv-decision'&&mode==='local'&&csrf){
    const token=++seq
    try{
     check(f.size<=4096)
     const value=JSON.parse(await f.text())
     if(token===seq){pending=parseSigned(value,item);render()}
    }catch{if(token===seq){pending=null;render('Select a signed JSON decision for this request. Never upload a private key.')}}
   }
  })
  await load(live()?'local':'sample')
 }
 return {view,start,validate,parseSigned,sample,board,packages}
})()
