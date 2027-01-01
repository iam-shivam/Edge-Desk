'use strict'
// Team credentials live only in HttpOnly cookies. Session and CSRF metadata stay in memory.
const accessDesk=(()=>{
 const auth='/api/v1/auth',inbox='/api/v1/approvals'
 const team=()=>!window.SNAPSHOT&&document.body.dataset.team==='true'
 const prefix=team()?document.body.dataset.prefix||'':''
 let current=null,token='',renewal=null,leaving=false,jump=null
 const raw=(...args)=>window.fetch(...args)
 let direct=raw
 const roles={admin:'Administrator',risk:'Risk manager',trader:'Trader',analyst:'Analyst',auditor:'Auditor'}
 const permissions={
  trade:['admin','trader'],halt:['admin','trader','risk'],resume:['admin','risk'],
  risk:['admin','risk'],research:['admin','risk','trader','analyst'],settle:['admin','risk','trader'],
  audit:['admin','risk'],approve:['admin','risk'],users:['admin'],history:['admin','auditor'],
  monitor:['admin','risk','auditor'],recover:['admin','risk'],
  book:['admin','trader','risk','auditor']
 }
 function can(permission){
  if(!team())return !['users','history','approve'].includes(permission)
  return !!current&&!!permissions[permission]?.includes(current.role)
 }
 const role=r=>roles[r]||r
 const field=(title,value)=>`<div><dt>${title}</dt><dd>${value}</dd></div>`
 const button=(action,text,id='',cls='')=>`<button type="button" class="${cls}" data-ac="${action}" data-id="${esc(id)}">${text}</button>`
 const submit=text=>`<button type="submit" class="ops-primary">${text}</button>`
 const {cash,badge,opt,nav,actions,go,request,warn,view}=ops
 const userField=`<label>Username<input name="username" minlength="3" maxlength="40" required autocapitalize="none" spellcheck="false" autocomplete="username"></label>`
 const password=(name,label,fresh=false)=>`<label>${label}<input type="password" name="${name}" autocomplete="${fresh?'new':'current'}-password" ${fresh?'minlength="12"':''} maxlength="128" required></label>`
 const sessionMatch=(a,b)=>a&&b&&a.session_id===b.session_id&&a.id===b.id&&a.role===b.role
 async function read(response){
  let result
  try{result=await response.json()}catch{throw Error('No valid response from the local service.')}
  if(!response.ok){
   const message=typeof result?.detail==='string'?result.detail:'Check the input and try again.'
   const seconds=Number(response.headers.get('Retry-After'))
   throw Error(message+(response.status===429&&seconds>0?` Try again in ${seconds} seconds.`:''))
  }
  return result
 }
 // Do not hand password fields to the idempotent request cache used for ledger operations.
 const authRequest=(path,body,transport=raw)=>{
  const headers={}
  if(current&&path!=='/session'&&path!=='/login')headers['X-Edge-Session']=current.session_id
  if(body!==undefined)Object.assign(headers,{'Content-Type':'application/json','X-Edge-CSRF':token})
  // Session bootstrap and rotation use the unwrapped transport, so they also
  // need the account path before any dashboard requests can be sent.
  return transport(prefix+auth+path,{method:body===undefined?'GET':'POST',headers,cache:'no-store',
   credentials:'same-origin',redirect:'error',body:body===undefined?undefined:JSON.stringify(body)})
 }
 async function session(){
  const data=await read(await authRequest('/session',undefined,direct))
  token=data.csrf
  return data
 }
 function leave(){
  if(leaving)return
  leaving=true
  current=null
  token=''
  // Hide the old principal's view immediately, then discard all page-scoped caches.
  document.body.removeAttribute('data-ready')
  $('clock').replaceChildren()
  $('area').replaceChildren()
  location.reload()
 }
 function locked(job){
  return navigator.locks?navigator.locks.request('edge-desk-session'+prefix,job):job()
 }
 async function identify(){
  const a=await session()
  if(a.user||!a.refresh_available)return a.user
  const r=await authRequest('/refresh',{},direct)
  if(r.status===401)return null
  return (await read(r)).user
 }
 function renew(){
  // Recheck the session under a browser lock. Another tab may already have
  // rotated the cookies. Only the original actor can retry a request.
  if(!renewal)renewal=locked(identify).then(next=>{
   if(!sessionMatch(current,next)){leave();return false}
   return true
  }).finally(()=>{renewal=null})
  return renewal
 }
 async function guarded(input,options){
  const isRequest=input instanceof Request
  const url=new URL(isRequest?input.url:input,location.href)
  if(url.origin!==location.origin)return direct(input,options)
  if(url.pathname.startsWith('/api/'))url.pathname=prefix+url.pathname
  else if(!url.pathname.startsWith(prefix+'/api/'))return direct(input,options)
  const actor=current
  if(!actor||leaving)throw Error('Sign in again.')
  let req=new Request(isRequest?input:url.href,options)
  if(isRequest&&req.url!==url.href){
   // Request URLs are immutable. Remap bounded API bodies as bytes so the
   // replacement still has a Content-Length for the local HTTP service.
   req=new Request(url.href,{method:req.method,headers:req.headers,cache:req.cache,
    signal:req.signal,credentials:req.credentials,body:req.body?await req.arrayBuffer():undefined})
  }
  req.headers.set('X-Edge-Session',actor.session_id)
  if(req.method==='POST'&&!req.headers.has('X-Edge-CSRF'))req.headers.set('X-Edge-CSRF',token)
  const result=await direct(req.clone(),{redirect:'error'})
  if(result.status!==401||leaving)return result
  if(!await renew()||!sessionMatch(actor,current))return result
  // Preserve body, method and idempotency key.
  return direct(req,{redirect:'error'})
 }
 function login(error){
  const root=document.createElement('div')
  root.id='access-gate'
  root.className='ops ac'
  const {workspace,org,account}=document.body.dataset
  const teamName=org&&account?org+' / '+account:workspace||'Paper trading'
  root.innerHTML=`<section>
   <div class="ac-login-top"><svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><rect x="4" y="10" width="16" height="11" rx="3"/><path d="M7 10V7a5 5 0 0 1 10 0v3M12 14v3"/></svg>
    <small>TEAM WORKSPACE</small></div>
   <h1>Sign in to Edge Desk</h1>
   <p>${esc(teamName)} · Paper trading only</p>
   ${error?`<p class="ops-error" role="alert">${esc(error.message)}</p>${button('retry','Retry connection')}`:
    `<form id="access-login">${userField}${password('password','Password')}
      <div role="alert"></div>${submit('Sign in →')}</form>`}
   <small>Use your local team account. Broker credentials are never needed here.</small>
   ${prefix?'<p><a href="/#workspaces">← Return to the home workspace</a></p>':''}
  </section>`
  document.body.append(root)
  root.addEventListener('click',e=>{
   e.stopPropagation()
   if(e.target.closest('[data-ac="retry"]'))location.reload()
  })
  if(error)return
  const form=root.querySelector('form')
  form.elements.username.focus()
  form.addEventListener('submit',async e=>{
   e.preventDefault()
   if(root.dataset.mutating)return
   root.dataset.mutating='1'
   const alert=form.querySelector('[role=alert]')
   alert.textContent=''
   const body=Object.fromEntries(new FormData(form))
   body.username=body.username.trim()
   try{
    const data=await locked(async()=>read(await authRequest('/login',body,direct)))
    if(data.user)leave()
    else throw Error('Sign-in failed.')
   }catch(ex){
    alert.className='ops-error'
    alert.textContent=ex.message
    form.elements.password.focus()
   }finally{
    form.elements.password.value=''
    delete root.dataset.mutating
   }
  })
 }
 async function init(){
  if(!team())return true
  direct=window.fetch.bind(window)
  window.fetch=guarded
  try{
   current=await locked(identify)
   if(!current){login();return false}
  }catch(e){login(e);return false}
  document.body.dataset.ready='true'
  // A restored tab must never surface an older principal's screen.
  window.addEventListener('pageshow',e=>{if(e.persisted)leave()})
  return true
 }
 async function logout(){
  if(!team()||!current)return
  await locked(async()=>read(await authRequest('/logout',{},direct)))
  leave()
 }
 function header(){
  return current?`<button type="button" class="ac-user" data-tab="23" title="Account and access"><span class="dot"></span>${esc(current.username)} · ${esc(role(current.role))}</button>`:''
 }
 async function propose(operation,payload,revision){
  if(!team()||!can(operation==='margin'?'trade':operation==='settle'?'settle':'approve'))throw Error('This account cannot submit this request.')
  const data=await request(inbox,{operation,payload,revision},token)
  jump=data.item.id
  go(24)
  return data
 }
 // Read-only examples have no relationship to the live account or its credentials.
 const examples={
  me:{id:1,username:'maya',role:'admin'},
  users:[{id:1,username:'maya',role:'admin',enabled:true},{id:2,username:'kabir',role:'risk',enabled:true},
   {id:3,username:'diya',role:'trader',enabled:true},{id:4,username:'aarav',role:'auditor',enabled:false}],
  sessions:[{username:'maya',role:'admin',created:'2025-02-14T09:05',expires:'2025-02-14T17:05',current:true},
   {username:'kabir',role:'risk',created:'2025-02-14T09:10',expires:'2025-02-14T17:10'}],
  history:[{at:'2025-02-14T09:10',actor:'kabir',target:'kabir',event:'LOGIN',detail:'Signed in'},
   {at:'2025-02-14T09:09',actor:'maya',target:'aarav',event:'DISABLE',detail:'Access paused'}],
  revision:18,version:5,
  items:[
   {id:4,operation:'limits',revision:18,maker:'kabir',maker_id:2,created:'2025-02-14T12:40',status:'PENDING',
    payload:{max_order:1500000,max_symbol:5000000,max_gross:9000000,daily_loss:200000},
    preview:{previous:{max_order:2000000,max_symbol:5000000,max_gross:9500000,daily_loss:300000},cancelled:['P-012','P-017']}},
   {id:3,operation:'calendar',revision:18,version:5,maker:'maya',maker_id:1,created:'2025-02-14T11:23',
    status:'PENDING',payload:{as_of:'2025-02-14',holidays:['2025-02-26','2025-03-14']}},
   {id:2,operation:'adjust',revision:18,version:4,maker:'kabir',maker_id:2,created:'2025-02-14T10:15',
    status:'APPROVED',payload:{as_of:'2025-02-14',amount:-1750,reason:'Correct a duplicate credit'},
    preview:{cash_delta:-1750,snapshot:{settled_cash:9998250}},
    checker:'maya',decided:'2025-02-14T10:22',note:'Verified against the sample statement.'},
   {id:1,operation:'settle',revision:16,version:3,maker:'diya',maker_id:3,created:'2025-02-14T09:26',
    status:'REJECTED',payload:{as_of:'2025-02-14'},checker:'kabir',decided:'2025-02-14T09:47',
    note:'Request a new batch after checking the cash balance.'}]
 }
 const demo=()=>team()?'':notice('Read-only fictional example. Start <code>TeamDesk.cmd</code> for team access. On the first run, the launcher guides you through administrator setup.')
 const names={margin:'Margin collateral',limits:'Trading limits',settle:'Settle due fills',calendar:'Settlement calendar',adjust:'Cash adjustment',action:'Corporate action'}
 const rights={admin:'Manage users, review requests and place paper orders.',risk:'Review requests, manage risk and propose changes.',
  trader:'Place paper orders and request settlement.',analyst:'Run research and compare strategies.',auditor:'Inspect records, approvals and access history.'}
 const roleList=r=>Object.entries(roles).map(([k,v])=>opt(k,v,r===k)).join('')
 const title=(name,aside='')=>`<div class="row ac-title"><h2>${name}</h2>${aside}</div>`
 function users(data){
  if(!data.users)return ''
  const rows=data.users.map(u=>{
   const edit=team()&&data.me.id!==u.id
   const picker=edit?`<select aria-label="Role for ${esc(u.username)}" data-role="${esc(u.id)}">${roleList(u.role)}</select>`:esc(role(u.role))
   const manage=edit?actions(button('save','Change role',u.id)+button('toggle',u.enabled?'Disable':'Enable',u.id,u.enabled?'ac-negative':'')):''
   return [esc(u.username)+(u.id===data.me.id?' · You':''),picker,badge(u.enabled?'Enabled':'Disabled',u.enabled?'ok':''),manage]
  })
  return `<section>${title('Workspace members',badge(data.users.length+' accounts'))}
   ${table(['Username','Role','Access',''],rows)}
   ${team()?`<form class="ac-create" id="access-create"><h3>Create an account</h3>
    <div class="ac-inline">${userField}<label>Role<select name="role">${roleList('analyst')}</select></label>
     ${password('password','Initial password',true)}${submit('Create user')}</div>
    <small>Use 3–40 lowercase letters, digits, dots, dashes or underscores. Start with a letter. Passwords require at least 12 characters.</small>
    </form>`:''}
  </section>`
 }
 function account(data){
  const me=data.me
  const sessions=table(['User','Started · IST','Expires · IST',''],data.sessions.map(s=>[
   esc(s.username),dt(s.created),dt(s.expires),s.current?badge('This session','ok'):team()?button('revoke','Revoke',s.id):badge('Active')]))
  const history=data.history?box('Access history',table(['Time · IST','Event','Actor','Account','Detail'],
   data.history.map(h=>[dt(h.at),esc(h.event),esc(h.actor),esc(h.target),esc(h.detail)]),'No recorded access events.')):''
  const security=team()?`<form id="access-password">${password('current_password','Current password')}
   ${password('new_password','New password',true)}<small>At least 12 characters. You will need to sign in again.</small>
   ${submit('Change password')}</form>`:''
  return `<section class="ac-identity">
   <div class="ac-avatar">${esc(me.username[0].toUpperCase())}</div>
   <div><div class="actions"><strong>${esc(me.username)}</strong>${badge(role(me.role),'ok')}</div>
   <p>${esc(rights[me.role])}</p></div>
   ${actions((can('book')?nav(24,'Approval inbox →'):'')+(team()?button('logout','Sign out'):''))}
  </section>
  <div class="ac-security"><section>${title(me.role==='admin'?'Active sessions':'Your sessions',team()?button('reload','Refresh'):badge('Fictional'))}
  ${sessions}</section>
  ${team()?box('Change password',security):box('Role permissions',Object.entries(rights).map(([k,v])=>`<div class="line"><strong>${role(k)}</strong> · ${v}</div>`).join(''))}</div>
  ${users(data)}${history}`
 }
 function fields(a){
  const p=a.payload,preview=a.preview
  if(a.operation==='margin')return field('Instrument',esc(p.symbol))+field('Request',esc(p.action))+
    field('Mark',cash(preview.previous.mark))+field('Credit change',cash(preview.updated.eligible-preview.previous.eligible))
  const amount=a.operation==='adjust'?field('Signed adjustment',cash(p.amount))+field('Reason',esc(p.reason)):''
  const limits=a.operation==='limits'?field('Orders to cancel',preview?.cancelled?.length?
   preview.cancelled.map(esc).join(', '):'None'):''
  const action=a.operation==='action'?field('Stock',esc(p.symbol))+field('Action',esc(p.kind))+
   (p.kind==='DIVIDEND'?field('Per share',cash(p.amount)):field('Ratio',esc(p.numerator)+' / '+esc(p.denominator))):''
  const holidays=a.operation==='calendar'?field('Non-settlement dates',p.holidays?.length?p.holidays.map(esc).join(', '):'Clear custom holidays'):''
  const batch=preview?.batch?field('Fills due',n(preview.batch.length)):''
  const after=preview?.snapshot?.settled_cash,delta=preview?.cash_delta??0
  const balance=Number.isFinite(after)?field('Settled cash before',cash(after-delta))+
   field('Settled cash if applied',cash(after)):''
  const change=Number.isFinite(preview?.cash_delta)&&a.operation!=='adjust'?
   field('Cash change',(delta>0?'+':'')+cash(delta)):''
  const shares=Number.isFinite(preview?.eligible_qty)?field('Eligible shares',n(preview.eligible_qty))+
   (Number.isFinite(preview.share_delta)?field('Additional shares','+'+n(preview.share_delta)):''):''
  return (p.as_of?field('Effective date',esc(p.as_of)):'')+amount+limits+action+holidays+
   batch+shares+change+balance
 }
 function reviewRows(a){
  if(a.operation==='margin'){
   const {previous,updated}=a.preview
   return table(['Collateral','Before','Proposed'],[
    ['Pledged units',previous.pledged,updated.pledged],
    ['Haircut',previous.haircut/100+'%',updated.haircut/100+'%'],
    ['Credit',cash(previous.eligible),cash(updated.eligible)]])
  }
  if(a.operation==='limits'){
   const old=a.preview?.previous
   const labels={max_order:'Per order',max_symbol:'Per stock',max_gross:'Gross exposure',daily_loss:'Daily loss'}
   return table(['Limit','Before','Proposed'],Object.entries(labels).map(([k,label])=>[
    label,cash(old?.[k]),old?.[k]===a.payload[k]?cash(a.payload[k]):'<strong>'+cash(a.payload[k])+'</strong>']))
  }
  if(a.preview?.batch?.length)return table(['Fill ID','Stock','Side','Shares','Value'],
   a.preview.batch.map(f=>[esc(f.id),esc(f.symbol),esc(f.side),n(f.qty),cash(f.amount)]))
  return ''
 }
 const pending=a=>a.status==='PENDING'
 const stale=(a,data)=>a.operation==='margin'?a.margin_stale:a.revision!==data.revision||(a.operation!=='limits'&&a.version!==data.version)
 const mine=(a,data)=>a.maker_id===data.me.id
 const status=(a,data)=>pending(a)&&stale(a,data)?badge('Stale','bad'):
  badge(a.status,({PENDING:'due',APPROVED:'ok',REJECTED:'bad'})[a.status]||'')
 function decisions(a,data){
  if(!pending(a))return `<div class="ac-result"><h3>${esc(a.status)} · ${esc(a.checker)} · ${dt(a.decided)} IST</h3>
   ${a.note?`<p>${esc(a.note)}</p>`:''}${a.receipt?.at?`<small>Posted ${dt(a.receipt.at)} IST</small>`:''}</div>`
  const own=mine(a,data),old=stale(a,data),review=can('approve')
  const text=old?'The paper account or settlement book has changed. Request a fresh review.':
   own?'A different administrator or risk manager must review your request.':
   !team()?'In team mode a second reviewer can approve or reject this request.':
   review?'Approval immediately applies this change to the paper workspace.':'Your account has read-only access to this request.'
  const controls=own?button('cancel','Cancel request','', 'ac-negative'):review?
   (old?'':button('approve','Approve','','ops-primary'))+button('reject','Reject','','ac-negative'):''
  return `<p class="${old?'amber':''}">${text}</p>
   ${team()&&controls?`<form id="access-decision">
    <label>Review note${own?' · optional':' · required to reject'}<input type="text" maxlength="240" name="note"></label>
    ${actions(controls)}</form>`:''}`
 }
 function detail(a,data){
  if(!a)return '<div class="empty">Choose a request to inspect its proposed changes.</div>'
  return `${title('Request #'+esc(a.id),status(a,data))}<h3>${esc(names[a.operation])}</h3>
   <p>Submitted by <strong>${esc(a.maker)}</strong> · ${dt(a.created)} IST</p>
   ${reviewRows(a)}<dl class="ac-facts">${fields(a)}
    ${field(a.operation==='margin'?'Margin revision':'Account revision',esc(a.revision))}${!['limits','margin'].includes(a.operation)?field('Book version',esc(a.version)):''}</dl>
   ${a.digest?`<details><summary>Request fingerprint</summary><code>${esc(a.digest)}</code></details>`:''}
   ${decisions(a,data)}`
 }
 function approvals(data,state){
  const list=data.items
  const scope={Pending:pending,Mine:a=>mine(a,data),History:a=>!pending(a),All:()=>true}
  const rows=list.filter(scope[state.filter]), selected=rows.find(a=>a.id===state.id)||rows[0]
  state.id=selected?.id
  const counts=tiles([
   tile('Pending',list.filter(pending).length,'Awaiting a decision'),
   tile('Submitted by me',list.filter(a=>mine(a,data)&&pending(a)).length,'Open requests'),
   tile('Stale',list.filter(a=>pending(a)&&stale(a,data)).length,'Need resubmission'),
   tile('Decided',list.filter(a=>!pending(a)).length,'In recent history')])
  return `<div class="row ops-top">${actions(badge('Paper only')+`<small>Account r${esc(data.revision)} · Book v${esc(data.version)}</small>`)}
   ${actions((team()?button('reload','Refresh'):'')+nav(23,'Account &amp; access'))}</div>${counts}
   <div class="ac-review"><section>
    ${title('Requests',badge(rows.length+' shown'))}
    <div class="actions ac-filters">${Object.keys(scope).map(k=>button('filter',k,k,k===state.filter?'active':'')).join('')}</div>
    <div class="ac-list">${rows.map(a=>button('select',
     `<span><strong>#${esc(a.id)} · ${esc(names[a.operation])}</strong>${status(a,data)}</span>
      <small>${esc(a.maker)} · ${dt(a.created)} IST</small>`,a.id,a===selected?'active':'')).join('')||
     '<p class="empty">No matching requests. Check another filter or refresh the inbox.</p>'}</div></section>
   <section id="ac-detail">${detail(selected,data)}</section></div>
   <small>Paper limits and settlement changes require a second reviewer. Use the relevant desk to make a proposal.</small>
   ${team()?actions((can('risk')?nav(14,'Paper desk'):'')+(can('settle')?nav(21,'Settlement'):'')+(can('audit')?nav(22,'Financial audit'):'')):''}`
 }
 function start(){
  const el=$('ops-'+tab),accountTab=tab===23
  const state={filter:'Pending',id:accountTab?null:jump}
  if(!accountTab)jump=null
  let data,confirmAction=null
  el.classList.add('ac')
  function draw(msg=''){
   if(!el.isConnected)return
   confirmAction=null
   el.innerHTML=`<div role="alert"></div><div id="ac-confirm"></div>${demo()}
    ${msg?`<div class="ops-success" role="status">${esc(msg)}</div>`:''}${accountTab?account(data):approvals(data,state)}`
  }
  async function load(msg){
   if(!team())data=examples
   else if(accountTab){
    const [s,u,h]=await Promise.all([request(auth+'/sessions'),can('users')?request(auth+'/users'):null,
     can('history')?request(auth+'/history'):null])
    data={me:current,sessions:s.sessions,users:u?.users,history:h?.history}
   }else{
    if(!can('book'))throw Error('This role cannot view approvals.')
    data={me:current,...await request(inbox)}
   }
   draw(msg)
  }
  async function run(job){
   if(!el.isConnected||el.dataset.mutating)return
   el.dataset.mutating='1'
   try{await job()}catch(ex){warn(el,ex)}finally{delete el.dataset.mutating}
  }
  function dismiss(){
   confirmAction=null
   el.querySelector('#ac-confirm')?.replaceChildren()
  }
  function review(text,job){
   confirmAction=job
   const panel=el.querySelector('#ac-confirm')
   panel.innerHTML=`<div class="ops-review" role="status"><strong>${esc(text)}</strong>
   ${actions(button('confirm','Confirm','','ops-primary')+button('dismiss','Go back'))}</div>`
   panel.scrollIntoView({block:'nearest'})
   panel.querySelector('[data-ac=confirm]').focus({preventScroll:true})
  }
  function decision(action){
   const item=data.items.find(a=>a.id===state.id)
   if(!item||!pending(item))return
   if(action==='cancel'?!mine(item,data):mine(item,data)||!can('approve'))return
   if(action==='approve'&&stale(item,data))return
   const field=$('access-decision').elements.note
   const note=field.value.trim()
   if(action==='reject'&&!note){
    field.setCustomValidity('Give a reason to reject the request.')
    field.reportValidity()
    return
   }
   const verb={approve:'Approve and apply',reject:'Reject',cancel:'Cancel'}[action]
   review(`${verb} request #${item.id} · ${names[item.operation]}?${note?' '+note:''}`,async()=>{
    const response=await request(inbox+'/'+item.id+'/'+action,{note},token)
    state.filter='History'
    await load(`Request #${item.id} · ${response.item.status.toLowerCase()}`)
   })
  }
  function editUser(action,id){
   const u=data.users.find(x=>String(x.id)===id)
   if(!u||u.id===current.id||!can('users'))return
   const next=el.querySelector('[data-role="'+u.id+'"]').value
   if(action==='save'&&next===u.role)throw Error('Choose a different role first.')
   const body=action==='save'?{role:next}:{enabled:!u.enabled}
   const label=action==='save'?`Change ${u.username} from ${role(u.role)} to ${role(next)}`:
    `${u.enabled?'Disable':'Enable'} ${u.username}`
   review(label+'?',async()=>{
    await read(await authRequest('/users/'+u.id,body))
    await load('Account updated.')
   })
  }
  el.addEventListener('click',e=>{
   const b=e.target.closest('[data-ac]')
   if(!b)return
   e.stopPropagation()
   if(el.dataset.mutating)return
   const {ac:key,id}=b.dataset
   if(key==='filter'||key==='select'){
    if(key==='filter')state.filter=id
    else state.id=Number(id)
    draw()
    if(key==='select'&&matchMedia('(max-width: 860px)').matches)$('ac-detail').scrollIntoView({block:'start'})
    return
   }
   if(!team())return
   run(async()=>{
    if(key==='confirm'){
     const job=confirmAction
     dismiss()
     if(job)await job()
     return
    }
    dismiss()
    if(key==='reload')return load()
    if(key==='logout')return logout()
    if(key==='save'||key==='toggle')return editUser(key,id)
    if(['approve','reject','cancel'].includes(key))return decision(key)
    if(key==='revoke'){
     const s=data.sessions.find(row=>row.id===id)
     if(!s||s.current)return
     review(`End the session for ${s.username} opened at ${s.created.slice(0,16).replace('T',' ')} IST?`,async()=>{
      const r=await read(await authRequest('/revoke',{id}))
      if(r.current)leave()
      else await load('Session revoked.')
     })
    }
   })
  })
  el.addEventListener('input',e=>{dismiss();e.target.setCustomValidity?.('')})
  el.addEventListener('submit',e=>{
   e.preventDefault()
   const form=e.target,create=form.id==='access-create'
   if(!team()||(!create&&form.id!=='access-password'))return
   run(async()=>{
    dismiss()
    const body=Object.fromEntries(new FormData(form))
    if(create)body.username=body.username.trim()
    try{
     await read(await authRequest(create?'/users':'/password',body))
     if(create)await load(`Created ${body.username}.`)
     else leave()
    }finally{form.querySelectorAll('input[type=password]').forEach(f=>f.value='')}
   })
  })
  run(()=>load())
 }
 return {init,team,prefix,user:()=>current,can,csrf:()=>token,header,logout,propose,view,start}
})()
