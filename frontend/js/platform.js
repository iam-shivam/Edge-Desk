'use strict'
// Workspaces and credential controls are active only inside an authenticated team session.
const platformDesk=(()=>{
 const {view,live,badge,actions,opt,nav,request,warn}=ops
 const pages={28:'Workspaces',29:'API keys',30:'Usage & limits'}
 const endpoints={28:'/api/v1/workspaces',29:'/api/v1/keys',30:'/api/v1/usage'}
 const scopes={market:'/api/state',paper:'/api/v1/paper',research:'/api/v1/experiments',
  risk:'/api/v1/risk',operations:'/api/v1/ops/overview',metrics:'/api/v1/ops/metrics'}
 const budgets={credential_rpm:['Requests per credential / min',60000],account_rpm:['Account requests / min',600000],
  daily_jobs:['Jobs per day',100000],active_jobs:['Active jobs',1000]}
 const slug='[a-z][a-z0-9_]{0,23}'
 const valid=new RegExp('^'+slug+'$')
 const session=()=>live()&&accessDesk.team()&&!!accessDesk.user()
 const admin=()=>session()&&accessDesk.can('users')
 const here=()=>session()?[document.body.dataset.org||'home',document.body.dataset.account||'main']:['home','main']
 const idFor=x=>x.org+'/'+x.account
 const button=(action,text,id='',cls='')=>`<button type="button" class="${cls}" data-pf="${action}" data-id="${esc(id)}">${text}</button>`
 const submit=label=>`<button type="submit" class="ops-primary">${label}</button>`
 const panel=(title,aside,body,cls='')=>`<section class="${cls}"><div class="row pf-heading"><h2>${title}</h2>${aside}</div>${body}</section>`
 const stamp=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Kolkata',day:'2-digit',month:'short',year:'numeric',
  hour:'2-digit',minute:'2-digit',hourCycle:'h23'})
 function time(at){
  if(at==null)return '—'
  const d=new Date(typeof at==='number'?at*1000:at)
  return Number.isFinite(+d)?stamp.format(d).replace(',',''):'—'
 }
 function header(){
  return session()?`<button type="button" class="pf-switch" data-tab="28" title="Switch workspace" aria-label="Workspaces · ${esc(here().join('/'))}">
   <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4">
    <rect x="1" y="1" width="5" height="5" rx="1"/><rect x="10" y="1" width="5" height="5" rx="1"/>
    <rect x="1" y="10" width="5" height="5" rx="1"/><rect x="10" y="10" width="5" height="5" rx="1"/></svg>
   <span>${esc(here().join(' / '))}</span> ↗</button>`:''
 }
 function path(org,account){
  if(typeof org!=='string'||typeof account!=='string'||!valid.test(org)||!valid.test(account))
   throw Error('Use lowercase workspace IDs starting with a letter.')
  return org==='home'&&account==='main'?'/':`/w/${org}/${account}/`
 }
 function example(page){
  const at='2025-02-14T13:07:00+05:30'
  if(page===28){
   const organizations=[['home','Home',[['main','Team desk',true],['research','Strategy research',true]]],
    ['lotus','Lotus Capital',[['main','Cash equities',true],['sandbox','Training account',false]]]]
    .map(([org,org_name,rows])=>({org,name:org_name,enabled:true,accounts:rows.map(([account,name,enabled])=>
      ({org,account,name,enabled,org_name,url:path(org,account)}))}))
   return {organizations,current:organizations[0].accounts[0],can_manage:false,history:[
    {at,actor:'maya',action:'Account suspended',org:'lotus',account:'sandbox'}]}
  }
  if(page===29)return {default_days:7,max_days:30,
   available:{market:'Market snapshots',research:'Experiments and research',operations:'Event monitoring'},
   keys:[{id:7,label:'Research notebook',username:'maya',hint:'8d32',scopes:['market','research'],status:'active',created:at,
     expires:'2025-02-21T13:07:00+05:30',last_used:'2025-02-14T13:28:00+05:30'},
    {id:2,label:'Team monitor',username:'diya',hint:'e81b',scopes:['operations'],status:'revoked',
     created:'2025-02-01T09:00:00+05:30',expires:'2025-02-15T09:00:00+05:30',last_used:null}],
   history:[{at,actor:'maya',event:'Key created',target:'Research notebook',detail:'Read access to market and research'}]}
  const limits={credential_rpm:600,account_rpm:3000,daily_jobs:100,active_jobs:8}
  return {limits,version:2,can_edit:false,requests:{credential:93,account:1261,reset:Date.parse('2025-02-14T13:30:00+05:30')/1000},
   daily:{day:'2025-02-14',risk:25,experiment:12,replay:7,used:44,reset:Date.parse('2025-02-15T00:00:00+05:30')/1000},
   active:{risk:3,experiment:4,used:7},
   history:[{version:2,at,actor:'maya',reason:'Expand research capacity',before:{...limits,active_jobs:4},after:limits}]}
 }
 function top(page){
  const links=Object.keys(pages).filter(i=>+i!==page).map(i=>nav(i,pages[i])).join('')
  const status=session()?badge('Team')+`<code>${esc(here().join(' / '))}</code>`:badge('Fictional example','due')
  return `<div class="row ops-top">${actions(status)}${actions(links+(session()?button('refresh','Refresh'):''))}</div>
   ${session()?'':notice('Read-only fictional example. Start <code>TeamDesk.cmd</code> and sign in to manage your own workspace.') }`
 }
 const slugInput=(name,label,value='')=>`<label>${label}<input name="${name}" maxlength="24" pattern="${slug}" value="${esc(value)}"
  title="Start with a lowercase letter. Use lowercase letters, numbers or underscores." autocapitalize="none" spellcheck="false" required></label>`
 function provision(d,org){
  const title=org?'New organization':'New account'
  const list=d.organizations.filter(o=>o.enabled)
  return panel(title,'',`<form id="pf-create-${org?'org':'account'}" autocomplete="off">
   ${org?slugInput('org','Organization ID'):
    `<label>Organization<select name="org" required>${list.map(o=>opt(o.org,o.name+' · '+o.org,false)).join('')}</select></label>
     ${slugInput('account','Account ID')}`}
   <label>Display name<input name="name" minlength="2" maxlength="64" required></label>
   <label>First admin username<input name="username" autocomplete="off" pattern="[a-z][a-z0-9_.\\x2d]{2,39}"
    minlength="3" maxlength="40" required spellcheck="false" autocapitalize="none"
    title="Use 3–40 lowercase letters, digits, dots, underscores or dashes. Start with a letter."></label>
   <label>First admin password<input type="password" name="password" autocomplete="new-password" minlength="12" maxlength="128" required></label>
   <small>${org?'Creates the main account. ':''}Use at least 12 characters for the password.</small>
   ${submit(org?'Create organization':'Create account')}</form>`)
 }
 function organization(o,d,manage){
  const controls=manage&&o.org!=='home'?button('org-status',o.enabled?'Suspend organization':'Resume organization',o.org,o.enabled?'pf-danger':''):''
  return `<div class="pf-org"><div class="row">${actions(`<strong>${esc(o.name)}</strong><code>${esc(o.org)}</code>`+
   (!o.enabled?badge('Suspended','bad'):''))}${controls}</div>
   ${o.accounts.map(a=>{
    const id=idFor(a), active=id===idFor(d.current), available=a.enabled&&o.enabled
    const state=active?badge('Current','ok'):available?badge('Active'):badge('Suspended','bad')
    return `<div class="pf-account"><div><strong>${esc(a.name)}</strong><code>${esc(id)}</code></div>
     ${actions(state+(session()&&available&&!active?button('open','Open ↗',id):'')+
      (manage&&id!=='home/main'&&o.enabled?button('account-status',a.enabled?'Suspend':'Resume',id,a.enabled?'pf-danger':''):''))}</div>`
   }).join('')}</div>`
 }
 function directory(d){
  const manage=admin()&&d.can_manage
  const list=d.organizations
  const current=`<div class="pf-identity"><small>Current organization</small><strong>${esc(d.current.org_name)}</strong>
   <div>${esc(d.current.name)} · <code>${esc(idFor(d.current))}</code></div></div>`
  const launcher=panel('Open a workspace','',current+`<p>Use the organization and account IDs to open another paper workspace. Each has its own team sign-in.</p>`+
   (session()?`<form id="pf-switch">${slugInput('org','Organization ID')}${slugInput('account','Account ID','main')}
    ${actions(submit('Open workspace ↗')+(idFor(d.current)!=='home/main'?button('home','Return home'):''))}</form>
    <small>IDs start with a letter and use up to 24 lowercase letters, digits or underscores.</small>`:''))
  const previous=d.history?.length?box('Workspace history',table(['Time · IST','Actor','Action','Organization','Account'],
   d.history.map(x=>[time(x.at),esc(x.actor),esc(x.action),esc(x.org),esc(x.account)]))):''
  return `<div class="pf-split">${panel('Directory',badge(n(list.reduce((a,o)=>a+o.accounts.length,0))+' visible'),
   list.map(o=>organization(o,d,manage)).join('')+(!manage&&session()?'<p>Only this account is visible here. Open another account using its IDs.</p>':''))}
   ${launcher}</div>
   ${manage?`<div class="pf-pair">${provision(d,true)}${provision(d,false)}</div>`:''}${previous}`
 }
 function keyCard(k){
  const active=k.status==='active'
  const manage=session()&&active
  const suffix=String(k.hint||'').slice(-4)
  const status=badge(k.status,active?'ok':k.status==='expired'?'due':'')
  return `<div class="pf-key"><div class="row">${actions(`<strong>${esc(k.label)}</strong>`+status)}
    <code>•••• ${esc(suffix)}</code></div>
   <div class="pf-key-owner">${esc(k.username)} · Created ${time(k.created)} IST</div>
   ${actions(k.scopes.map(s=>badge(s)).join(''))}
   <dl class="pf-times"><div><dt>Expires · IST</dt><dd>${time(k.expires)}</dd></div>
    <div><dt>Last verified · IST</dt><dd>${k.last_used?time(k.last_used):'Never'}</dd></div></dl>
   ${manage?actions((k.can_rotate?button('rotate','Rotate',k.id):'')+
    (k.can_revoke?button('revoke','Revoke',k.id,'pf-danger'):'')):''}</div>`
 }
 function credentials(d){
  const active=d.keys.filter(k=>k.status==='active')
  const count=session()?active.filter(k=>k.owner_id===accessDesk.user().id).length:0
  const max=d.max_keys??10
  const permissions=Object.entries(d.available)
  const form=session()&&permissions.length&&count<max?`<form id="pf-key" autocomplete="off">
   <label>Key label<input name="label" required maxlength="60" placeholder="e.g. Research notebook"></label>
   <label>Lifetime in days<input type="number" min="1" max="${esc(d.max_days)}" required name="expires_days" value="${esc(d.default_days)}"></label>
   <fieldset><legend>Read permissions</legend>
    ${permissions.map(([k,desc])=>`<label><input type="checkbox" name="scopes" value="${esc(k)}"><span>
     <strong>${esc(k)}</strong><small>${esc(desc)}</small></span></label>`).join('')}</fieldset>
   ${submit('Create API key')}</form>`:
   session()?'<p>'+(count>=max?'Revoke an active key to create another.':'No API scopes are available for this account.')+'</p>':''
  const docs=panel('Use a read-only key','',`<p>Send the key in the HTTP authorization header for this account. Keep it out of URLs, logs and source code.</p>
    <code>Authorization: Bearer &lt;your-key&gt;</code>
    ${table(['Scope','Example GET path'],permissions.filter(([k])=>Object.hasOwn(scopes,k)).map(([k])=>[
     esc(k),`<code>${esc(path(...here()).slice(0,-1)+scopes[k])}</code>`]))}
    <small>Signing out leaves keys active. A password change, role change or account disablement revokes existing keys.</small>`)
  const history=d.history?.length?box('Key history',table(['Time · IST','Actor','Action','Target','Detail'],
    d.history.map(h=>[time(h.at),esc(h.actor),esc(h.event),esc(h.target),esc(h.detail)]))):''
  return `<div class="pf-split"><div>${panel('Key inventory',badge(n(active.length)+' active'),
   d.keys.map(keyCard).join('')||'<p class="empty">No keys issued. Create a key with just the scopes you need.</p>')}</div>
   <div>${session()?panel('Create a key',badge(count+' / '+max+' yours'),
    '<p>The key appears once. Save it securely as soon as it is issued.</p>'+form):''}${docs}</div></div>${history}`
 }
 function meter(name,used,limit,hint){
  const ratio=100*used/limit,level=ratio>=100?'full':ratio>=80?'near':''
  const remaining=Math.max(0,limit-used)
  return `<div class="pf-meter ${level}"><div class="row"><strong>${name}</strong><span>${n(ratio,1)}%</span></div>
   <div class="pf-used"><strong>${n(used)}</strong> / ${n(limit)}</div>
   <progress max="${esc(limit)}" value="${Math.min(used,limit)}" aria-label="${name}"></progress>
   <div class="row"><small>${n(remaining)} left</small><small>${hint}</small></div></div>`
 }
 function delta(before,after){
  return Object.entries(budgets).filter(([k])=>before?.[k]!==after[k]).map(([k,[label]])=>
   `<div>${label} · ${n(before?.[k])} → <strong>${n(after[k])}</strong></div>`).join('')
 }
 function usage(d){
  const {limits:l,requests:r,daily,active}=d
  const requests=panel('Request budgets',badge('Fixed minute'),
   meter('This credential',r.credential,l.credential_rpm,'Per minute')+
   meter('All credentials',r.account,l.account_rpm,'Shared budget')+
   `<p>The tighter limit applies. Both counters reset at ${time(r.reset)} IST.</p>`)
  const jobs=panel('Job budgets',badge(daily.day),
   meter('Daily submissions',daily.used,l.daily_jobs,`Risk ${n(daily.risk)} · Experiments ${n(daily.experiment)} · Saves ${n(daily.replay)}`)+
   meter('Active jobs',active.used,l.active_jobs,`Risk ${n(active.risk)} · Experiments ${n(active.experiment)}`)+
   `<p>The daily count resets at ${time(daily.reset)} IST.</p>`)
  const editor=admin()&&d.can_edit?panel('Change limits',badge('Version '+d.version),
   `<form id="pf-limits"><div class="pf-fields">
    ${Object.entries(budgets).map(([k,[label,max]])=>ops.input(label,k,l[k],1,max)).join('')}</div>
    <label>Reason<input required minlength="5" maxlength="200" name="reason" placeholder="Explain the change for the audit history"></label>
    ${submit('Review limits')}</form>`):''
  const changes=d.history?.length?panel('Limit history',badge('Version '+d.version),d.history.map(h=>
   `<div class="pf-change"><div class="row"><strong>v${esc(h.version)} · ${esc(h.actor)}</strong><small>${time(h.at)} IST</small></div>
    <p>${esc(h.reason)}</p>${delta(h.before,h.after)}</div>`).join('')):''
  return `<div class="pf-pair">${requests}${jobs}</div>
    ${notice('New risk jobs, experiment runs and replay saves count toward daily usage, including accepted jobs that fail. Active jobs include queued, running and retrying risk reports and experiments.')}
    ${editor}${changes}`
 }
 // Sensitive bodies never pass through ops.request's retry cache.
 async function sensitive(url,body,csrf){
  let response
  try{
   response=await fetch(url,{method:'POST',cache:'no-store',credentials:'same-origin',redirect:'error',
    headers:{'Content-Type':'application/json','X-Edge-CSRF':csrf},body:JSON.stringify(body)})
   const data=await response.json()
   if(!response.ok){
    const detail=typeof data.detail==='string'?data.detail:'Check the fields and permissions.'
    throw Error(detail)
   }
   return data
  }catch(e){
   if(!response||response.ok)throw Error('The result could not be read. Refresh and check the current records before trying again.')
   throw e
  }finally{if(body.password)body.password=''}
 }
 function protectSecret(input,zone){
  const expire=()=>{
   clearTimeout(timer)
   input.value=''
   zone.replaceChildren()
   document.removeEventListener('click',onTab,true)
   window.removeEventListener('pagehide',expire)
  }
  function onTab(e){if(e.target.closest('[data-tab]'))expire()}
  const timer=setTimeout(expire,60000)
  document.addEventListener('click',onTab,true)
  window.addEventListener('pagehide',expire)
  return expire
 }
 function reveal(zone,token){
  zone.innerHTML=`<section class="pf-reveal"><h2>Save your API key now</h2>
   <p>This is the only display. It clears in 60 seconds or when you leave this tab. Rotate the key if you lose it.</p>
   <label>API key<input id="pf-secret" type="text" readonly autocomplete="off" autocapitalize="none" spellcheck="false"></label>
   ${actions(button('copy','Copy key','','ops-primary')+button('dismiss','Hide permanently')+'<small id="pf-copy-status" role="status"></small>')}</section>`
  const field=$('pf-secret')
  field.value=token
  field.focus()
  zone.scrollIntoView({block:'nearest'})
  return protectSecret(field,zone)
 }
 function start(){
  const page=tab,el=$('ops-'+page),api=endpoints[page]
  el.classList.add('pf')
  let data,confirmation=null,clearSecret=null
  const allowed=admin
  function clear(){
   if(clearSecret)clearSecret()
   clearSecret=null
  }
  function cancel(){
   confirmation=null
   el.querySelector('#pf-confirm')?.replaceChildren()
  }
  function draw(message=''){
   if(!el.isConnected)return
   clear()
   confirmation=null
   const render={28:directory,29:credentials,30:usage}[page]
   el.innerHTML=`<div role="alert"></div>${top(page)}<div id="pf-once"></div>
    <div id="pf-confirm"></div>${message?`<div class="ops-success" role="status">${esc(message)}</div>`:''}${render(data)}`
  }
  async function load(message){
   data=session()?await request(api):example(page)
   draw(message)
  }
  function review(title,description,job){
   confirmation=job
   const zone=$('pf-confirm')
   zone.innerHTML=`<div class="ops-review" role="status"><strong>${esc(title)}</strong>${description}
    ${actions(button('confirm','Confirm','','ops-primary')+button('cancel','Cancel'))}</div>`
   zone.scrollIntoView({block:'nearest'})
   zone.querySelector('button').focus({preventScroll:true})
  }
  function switchAccount(org,account,row){
   const url=path(org,account)
   if(row&&row.url!==url)throw Error('The workspace path changed. Refresh the directory.')
   location.assign(url+'#workspaces')
  }
  function workspace(key,id){
   if(key==='home')return switchAccount('home','main')
   const org=data.organizations.find(o=>o.org===id.split('/')[0])
   if(!org)return
   const account=org.accounts.find(a=>idFor(a)===id)
   if(key==='open'){
    if(account?.enabled&&org.enabled)switchAccount(org.org,account.account,account)
    return
   }
   if(!data.can_manage||!allowed())return
   const group=key==='org-status',target=group?org:account
   if(!target||group&&org.org==='home'||!group&&idFor(target)==='home/main')return
   const command={org:org.org,enabled:!target.enabled}
   if(!group)command.account=account.account
   const action=target.enabled?'Suspend':'Resume'
   review(`${action} ${group?'organization':'account'} · ${id}?`,
    `<p>This changes access to ${group?'all accounts in this organization':'this paper account'}. Existing records will be retained.</p>`,
    async()=>{data=await request(api+'/status',command,data.csrf);draw('Workspace access updated.')})
  }
  async function keyChange(action,body,key){
   const suffix=key?'/'+key.id+'/'+action:''
   const result=await sensitive(api+suffix,body,accessDesk.csrf())
   if(!el.isConnected)return
   if(action==='revoke')return load('Key revoked.')
   // Render only public metadata. The secret goes directly into the new input,
   // never into the directory, templates, navigation or logs. Copy is explicit.
   if(!result.token||!result.key)throw Error('Refresh the inventory and check the key status.')
   const remaining=data.keys.filter(k=>k.id!==result.key.id).map(k=>k.id===key?.id?
    {...k,status:'rotated',can_rotate:false,can_revoke:false}:k)
   data.keys=[result.key,...remaining]
   draw((key?'Key rotated.':'Key created.')+' Refresh for the latest history.')
   clearSecret=reveal($('pf-once'),result.token)
   delete result.token
  }
  function keyReview(key,id){
   const target=data.keys.find(k=>String(k.id)===id)
   if(!target||target.status!=='active'||!target['can_'+key])return
   const rotate=key==='rotate'
   review((rotate?'Rotate':'Revoke')+' “'+target.label+'” for '+target.username+'?',
    `<p>The current key will stop working immediately. ${rotate?'A replacement will have the same permissions and a fresh lifetime.':'This cannot be undone.'}</p>`,
    ()=>keyChange(key,{},target))
  }
  function limits(fields){
   if(!allowed()||!data.can_edit)return
   const next=Object.fromEntries(Object.keys(budgets).map(k=>[k,Number(fields.get(k))]))
   const diff=delta(data.limits,next),reason=fields.get('reason').trim()
   if(!diff)throw Error('Change a limit before submitting.')
   if(reason.length<5)throw Error('Provide a reason of at least five characters.')
   const command={version:data.version,limits:next,reason}
   review('Apply these account limits?',diff+`<p>${esc(reason)}</p>`,async()=>{
    data=await request(api+'/limits',command,accessDesk.csrf())
    draw('Account limits saved.')
   })
  }
  async function run(job){
   if(!el.isConnected||el.dataset.mutating)return
   el.dataset.mutating='1'
   el.querySelector('[role=alert]')?.replaceChildren()
   try{await job()}catch(e){warn(el,e)}finally{delete el.dataset.mutating}
  }
  el.addEventListener('input',cancel)
  el.addEventListener('submit',e=>{
   e.preventDefault()
   if(!session())return
   const form=e.target
   run(async()=>{
    clear()
    cancel()
    const fields=new FormData(form)
    if(page===28&&form.id==='pf-switch')return switchAccount(fields.get('org'),fields.get('account'))
    if(page===28&&allowed()&&data.can_manage&&['pf-create-org','pf-create-account'].includes(form.id)){
     const url=api+(form.id==='pf-create-org'?'/organizations':'/accounts')
     const body=Object.fromEntries(fields)
     form.elements.password.value=''
     fields.delete('password')
     body.name=body.name.trim()
     if(body.name.length<2)throw Error('Use at least two characters in the display name.')
     data=await sensitive(url,body,data.csrf)
     draw('Workspace created. Open the account to sign in as its first administrator.')
     return
    }
    if(page===29&&form.id==='pf-key'){
     const label=fields.get('label').trim(),selected=fields.getAll('scopes')
     if(!label||!selected.length)throw Error('Provide a key label and select at least one permission.')
     return keyChange('create',{label,scopes:selected,expires_days:Number(fields.get('expires_days'))})
    }
    if(page===30&&form.id==='pf-limits')limits(fields)
   })
  })
  el.addEventListener('click',e=>{
   const b=e.target.closest('[data-pf]')
   if(!b)return
   e.stopPropagation()
   if(!session()||el.dataset.mutating)return
   const {pf:key,id}=b.dataset
   run(async()=>{
    if(key==='copy'){
     const field=$('pf-secret'),status=$('pf-copy-status')
     if(!field?.value)return
     try{
      await navigator.clipboard.writeText(field.value)
      status.textContent='Copied. Store it securely.'
     }catch{
      field.focus()
      field.select()
      status.textContent='Use your device’s Copy command.'
     }
     return
    }
    clear()
    if(key==='confirm'){
     const job=confirmation
     cancel()
     if(job)await job()
     return
    }
    cancel()
    if(key==='refresh')return load()
    if(page===28&&['home','open','org-status','account-status'].includes(key))workspace(key,id)
    if(page===29&&['rotate','revoke'].includes(key))keyReview(key,id)
   })
  })
  run(()=>load())
 }
 return {header,view,start}
})()
