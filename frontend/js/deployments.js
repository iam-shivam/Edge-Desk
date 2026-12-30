'use strict'
// Status files are evidence only. No shell access, deployment endpoints or upload requests.
const deploymentDesk=(()=>{
 const {live,view,request,save,nav,badge}=ops
 const button=(key,title)=>`<button type="button" data-deploy="${key}">${title}</button>`
 const time=v=>new Date(v).toLocaleString('en-GB',{dateStyle:'medium',timeStyle:'short',timeZone:'Asia/Kolkata'})+' IST'
 const label=x=>typeof x==='string'&&/^[\w.-]{1,48}$/.test(x)
 const hex=(x,len)=>typeof x==='string'&&x.length===len&&/^[a-f0-9]+$/.test(x)
 const date=v=>typeof v==='string'&&Number.isFinite(Date.parse(v))
 function validate(data){
  const release=r=>r&&label(r.version)&&hex(r.slot,32)&&hex(r.commit,40)&&hex(r.sha256,64)&&label(r.schema)&&
   date(r.activated)&&typeof r.isolated==='boolean'&&[r.revision,r.postings].every(i=>Number.isSafeInteger(i)&&i>=0)
  if(data?.format!=='edge-deployments-1'||(data.active!==null&&!release(data.active))||
     (data.previous!==null&&(!data.active||!release(data.previous)))||!Array.isArray(data.history)||
     data.history.length>30||data.history.some(e=>!e||!date(e.time)||!['deploy','rollback'].includes(e.action)||
       !['passed','failed'].includes(e.status)||typeof e.reason!=='string'||e.reason.length>240||
       !(e.commit===null||hex(e.commit,40))||!(e.version===null||label(e.version))||
       !Number.isFinite(e.seconds)||e.seconds<0))throw Error('Choose an Edge Desk deployment status report.')
  return data
 }
 function example(){
  const build=(v,k,t)=>({version:v,commit:k.repeat(40),sha256:k.repeat(64),slot:k.repeat(32),
   schema:'0022_recovery_control',activated:t,revision:62,postings:94,isolated:true})
  const a=build('paper-1.4.2','b','2025-02-14T08:15:00Z'),b=build('paper-1.4.1','a','2025-02-13T10:00:00Z')
  const event=(r,status,reason,seconds)=>({action:'deploy',status,reason,seconds,time:r.activated,version:r.version,commit:r.commit})
  return validate({format:'edge-deployments-1',active:a,previous:b,history:[
    event(a,'passed','API and ledger verified',8.21),
    event(build('paper-1.4.2-rc','c','2025-02-14T07:30:00Z'),'failed','Financial rows changed during release validation.',5.79),
    event(b,'passed','API and ledger verified',7.38)]})
 }
 const field=(label,value)=>`<div><small>${label}</small><strong>${value}</strong></div>`
 function cards(data,mode){
  const a=data?.active,b=data?.previous
  if(!a)return `<section><h2>No staged release</h2><p>This desk is running from source or the selected staging area is empty. Deploy a bundle in a separate folder or open its status report.</p></section>`
  const compatible=b&&a.schema===b.schema
  const failed=data.history[0]?.status==='failed'
  return `<div class="dep-pair"><section class="dep-active">
    <div class="row"><h2>Selected release</h2>${badge(mode==='live'?'Serving':'Snapshot','ok')}</div>
    <div class="dep-version">${esc(a.version)}</div>
    <div class="dep-commit"><code>${esc(a.commit.slice(0,12))}</code> · ${esc(time(a.activated))}</div>
    <div class="dep-fields">${field('Book revision',n(a.revision,0))}${field('Ledger postings',n(a.postings,0))}
      ${field('Python',a.isolated?'Isolated':'Host')}</div>
    <small>At validation · demo book only</small>
    <details><summary>Release identity</summary><p>Schema</p><code>${esc(a.schema)}</code>
     <p>SHA-256</p><code>${esc(a.sha256)}</code><p>Active slot</p><code>${esc(a.slot)}</code></details>
   </section>
   <section><div class="row"><h2>Rollback</h2>${badge(!b?'No previous release':compatible?'Schema matches':'Review required',compatible?'ok':'due')}</div>
    ${b?`<div class="dep-switch"><span>${esc(a.version)}</span><i aria-hidden="true">→</i><span>${esc(b.version)}</span></div>
    <p>${compatible?'The previous package will be checked against a copy of the latest paper book. The ledger stays current.':'Schema versions differ. Rollback is blocked pending migration review.'}</p>
    <small>Previous schema · ${esc(b.schema)}</small>`:'<p>A second successful deployment creates a rollback target.</p>'}
    ${compatible?`<details><summary>Rollback procedure</summary><p>Stop the managed instance first. Verify the slot with the status command. Use the same staging root and restart after verification.</p>
     <code>python deploy/release.py rollback --expected ${mode==='live'?esc(a.slot):'CURRENT_SLOT'}</code></details>`:''}
    ${failed?'<p class="dep-warn">Last attempt failed. The selected release is unchanged.</p>':''}
    </section></div>`
 }
 function timeline(list,filter){
  const rows=list.filter(r=>filter==='all'||r.status===filter)
  return `<section><div class="row"><h2>Deployment history</h2><div class="dep-tools">
   ${['all','passed','failed'].map(k=>`<button type="button" aria-pressed="${k===filter}" data-filter="${k}">${k[0].toUpperCase()+k.slice(1)}</button>`).join('')}
   </div></div>
   ${rows.map(r=>`<div class="dep-event"><div>${badge(r.status,r.status==='passed'?'ok':'bad')}</div>
    <div><strong>${r.action==='deploy'?'Deploy':'Rollback'} · ${esc(r.version||'Unverified bundle')}</strong>
    <small>${esc(time(r.time))}</small></div><span>${esc(r.reason)}</span><code>${n(r.seconds,2)} s</code></div>`).join('')||'<p>No matching attempts.</p>'}
    <small>Latest 30 attempts · select a result to filter</small></section>`
 }
 function guide(){
  return `<section><h2>Run staging locally</h2>
   <ol class="dep-rail"><li>Build a package</li><li>Verify the digest</li><li>Check a book copy</li><li>Switch release</li></ol>
   <details><summary>Terminal commands</summary>
    <p>Use a clean, committed checkout and an environment with the paper dependencies. Replace EXPECTED_SHA256 with the approved bundle digest.</p>
    <code>python deploy/release.py build --output local/edge.zip</code>
    <code>python deploy/release.py deploy --bundle local/edge.zip --sha256 EXPECTED_SHA256</code>
    <code>python deploy/release.py serve</code>
    <code>python deploy/release.py status --output local/stage.release.json</code>
    <p>Open the staged dashboard at 127.0.0.1 port 8788. Use a new output name for each export.</p></details>
   <small>Docker and AWS are optional. AWS staging requires a separately configured, approved workflow. This page has read-only access.</small></section>`
 }
 async function start(){
  const el=$('ops-46')
  el.classList.add('dep')
  let data=null,mode='source',filter='all',seq=0
  function render(message=''){
   if(!el.isConnected)return
   const names={live:'Managed staging',source:'Local checkout',example:'Fictional example',report:'Imported report'}
   el.innerHTML=`<div class="row ops-top">${badge(names[mode],mode==='live'?'ok':'due')}
    <div class="dep-tools">${nav(45,'Reliability centre')}${nav(47,'Canary releases')}${button('load','Open report')}
    ${data&&mode==='live'?button('save','Export status'):''}${button('reset',live()?'Refresh':'Reset example')}</div>
    <input id="dep-file" type="file" accept=".json,application/json" hidden></div>
    <div role="alert">${esc(message)}</div>
    ${mode==='report'?'<p>Local file view. Loading this report did not change the running application.</p>':''}
    ${cards(data,mode)}${data?timeline(data.history,filter):''}${guide()}`
  }
  async function update(file){
   const id=++seq
   try{
    let item,source
    if(file){
     if(file.size>131072)throw Error('Report exceeds 128 KiB.')
     item=validate(JSON.parse(await file.text()));source='report'
    }else if(live()){
     const status=await request('/api/v1/ops/deployments')
     item=status.managed?validate(status):null
     source=item?'live':'source'
    }else{item=example();source='example'}
    if(id!==seq)return
    data=item;mode=source;filter='all';render()
   }catch(e){
    if(id!==seq)return
    if(!file){data=null;mode='source'}
    render(e instanceof SyntaxError?'Invalid JSON report.':e.message)
   }
  }
  el.addEventListener('click',e=>{
   const b=e.target.closest('button')
   if(!b)return
   if(b.dataset.filter){filter=b.dataset.filter;render()}
   if(b.dataset.deploy==='load')el.querySelector('#dep-file').click()
   if(b.dataset.deploy==='reset')update()
   if(b.dataset.deploy==='save'&&mode==='live')save('stage.release.json',JSON.stringify(data,null,2),'application/json')
  })
  el.addEventListener('change',e=>{
   if(e.target.id==='dep-file'&&e.target.files[0])update(e.target.files[0])
  })
  await update()
 }
 return {view,start,validate,example,cards,timeline}
})()
