import {t as uiText,getLocale,useLocale} from './i18n/locale'
import {useState, useRef, useEffect, useLayoutEffect} from 'react'
import {focusRequests, restoreFocus} from './focus'
import {api,root,ApiError,setOrganization,abortPending} from './api'
import type {Code,Membership,User} from './api'
import type {Run,Tab} from './shared'
import {Editor} from './Editor'
import {GuestForm} from './GuestForm'
import {GuestIntake} from './GuestIntake'
import {Cases} from './Cases'
import {Inventory} from './availability/Inventory'
import {Channels} from './Channels'
import {Dialogues} from './Dialogues'
import {Summary} from './Summary'
import {Customers} from './Customers'
import {Team} from './Team'
import './workspace/workspace.css'
import {Login} from './workspace/Login'
import {sectionTitle, Sidebar, Topbar} from './workspace/WorkspaceChrome'
import {currentMembership,defaultProfile,defaultSection,destination} from './workspace/workspaceRules'
import {wc} from './workspace/copy'
import type {Preset} from './operations/queue'
import {forgetTabOpenings} from './guestSession'

type Target={kind:'case'|'dialogue';id:string}|{kind:'preset';preset:Preset['id']}
export function App(){
 const locale=useLocale()
 const [user,setUser]=useState<User|null>(null)
 const [orgs,setOrgs]=useState<Membership[]>([])
 const [org,setOrg]=useState('')
 const [code,setCode]=useState<Code>('hotel')
 const [tab,setTab]=useState<Tab>('process')
 const [busy,setBusy]=useState(false)
 const [commandBusy,setCommandBusy]=useState(false)
 const [error,setError]=useState('')
 const [note,setNote]=useState('')
 const [dirty,setDirty]=useState(false)
 const [checkingAccess,setCheckingAccess]=useState(true)
 const [switching,setSwitching]=useState(false)
 const [target,setTarget]=useState<Target>()
 const [navEpoch,setNavEpoch]=useState(0)
 const accessCheck=useRef(false)
 const accessScope=useRef({org:'',member:'',role:''})
 const locked=useRef(false)
 const screenGeneration=useRef(0)
 const loading=useRef(0)
 const focusBack=useRef<{el:HTMLElement,since:number}|null>(null)
 /** The fieldset is disabled while busy, and the browser then drops the focus to the page (5.3): remember the control. */
 function keepFocus(){const el=document.activeElement;if(el instanceof HTMLElement&&el!==document.body&&!focusBack.current)focusBack.current={el,since:focusRequests()}}
 // Right after the fieldset is disabled the browser has not dropped the focus yet: this is the control to return to
 // (a screen may have focused its own first field between the call and the commit).
 useLayoutEffect(()=>{
  const el=document.activeElement
  if(busy&&el instanceof HTMLElement&&el!==document.body)focusBack.current={el,since:focusRequests()}
 },[busy])
 // ...and give it back when the screen is enabled again, unless the screen has already moved the focus elsewhere.
 useEffect(()=>{
  if(busy)return
  const kept=focusBack.current;focusBack.current=null
  if(kept)restoreFocus(kept.el,kept.since)
 },[busy])
 function clearWorkspace(){
  screenGeneration.current++;loading.current=0;setBusy(locked.current);abortPending();setOrganization('');forgetTabOpenings(sessionStorage);setDirty(false);setTarget(undefined);setUser(null);setOrg('');setOrgs([]);accessScope.current={org:'',member:'',role:''}
 }
 async function revalidateAccess(){
  const scope=accessScope.current
  if(!scope.org||accessCheck.current)return
  accessCheck.current=true
  try{
   const actual=await api<User>('/api/'+encodeURIComponent(scope.org)+'/part1/me')
   if(accessScope.current===scope&&(actual.member!==scope.member||actual.role!==scope.role)){
    // A role change is a new authorization scope. Retire stale administrator screens.
    screenGeneration.current++;loading.current=0;setBusy(locked.current);abortPending();setDirty(false);setTarget(undefined);setNavEpoch(n=>n+1)
    accessScope.current={org:scope.org,member:actual.member,role:actual.role}
    setUser(actual);setOrgs(list=>currentMembership(list,scope.org,actual));setTab(defaultSection(actual));setCode(defaultProfile(actual));setError(wc(getLocale(),'roleChanged'))
   }
  }catch(e){
   // A forbidden action is not proof the tenant membership was revoked.
   // Remove protected content only after the tenant's own access check refuses.
   if(accessScope.current===scope&&e instanceof ApiError&&e.code==='denied'){
    clearWorkspace();setError(wc(getLocale(),'accessChanged'))
   }
  }finally{accessCheck.current=false}
 }
 function report(e:unknown){
  if(e instanceof Error&&e.name==='AbortError')return
  setError(e instanceof Error?e.message:uiText("Проверьте соединение"))
  if(e instanceof ApiError&&e.code==='denied')void revalidateAccess()
 }
 /** User commands: one at a time, so a double click cannot send a command twice. */
 const run:Run=async job=>{
  if(locked.current)return
  locked.current=true;setCommandBusy(true)
  setError('');setNote('');keepFocus();setBusy(true)
  try{await job()}catch(e){report(e)}
  finally{locked.current=false;setCommandBusy(false);setBusy(loading.current>0)}
 }
 /** Screen loads on mount: never dropped by a command in flight, so a quick switch cannot leave a screen empty. */
 const fetchScreen:Run=async job=>{
  const generation=screenGeneration.current
  loading.current++;keepFocus();setBusy(true)
  try{await job()}catch(e){if(generation===screenGeneration.current)report(e)}
  finally{if(generation===screenGeneration.current){loading.current--;setBusy(locked.current||loading.current>0)}}
 }
 function canLeave(){return !dirty||confirm(uiText("Есть несохранённые правки. Уйти без сохранения?"))}
 function go(next:Tab,other=code,request?:Target){
  if(!user||switching)return false
  const allowed=destination(user,code,next,other)
  if(!allowed){setError(wc(getLocale(),'destinationDenied'));return false}
  next=allowed.tab;other=allowed.profile
  if(next===tab&&other===code&&!request)return true
  if(!canLeave())return false
  // A read belongs to the old mounted screen, not the next one. Let it
  // finish without affecting the next screen's busy/error state; unlike a
  // tenant change, there is no reason to abort unrelated network commands.
  screenGeneration.current++;loading.current=0
  setBusy(locked.current);setDirty(false);setError('');setNote('');setTarget(request);if(request)setNavEpoch(n=>n+1);setTab(next);setCode(other)
  return true
 }
 function openCase(id:string,profile?:string){return id?go('cases',profile??code,{kind:'case',id}):false}
 function openDialogue(id:string,profile?:string){return id?go('dialogues',profile??code,{kind:'dialogue',id}):false}
 function openQueue(preset:Preset['id']){go('cases',code,{kind:'preset',preset})}
 function consume(){setTarget(t=>t===target?undefined:t)}
 async function enter(slug:string,list:Membership[]){
  // Fetch the candidate scope explicitly. The mutable API root is committed only on success.
  const who=await api<User>('/api/'+encodeURIComponent(slug)+'/part1/me')
  setOrganization(slug);setOrg(slug);setOrgs(currentMembership(list,slug,who))
  accessScope.current={org:slug,member:who.member,role:who.role}
  setTarget(undefined);setDirty(false);setTab(defaultSection(who));setCode(defaultProfile(who));setUser(who)
 }
 async function identify(){
  const list=(await api<{memberships:Membership[]}>('/api/part1/memberships')).memberships
  if(!list.length)throw Error(uiText("У этой учётной записи нет доступных организаций."))
  await enter(list.find(m=>'/api/'+m.slug===root)?.slug??list[0].slug,list)
 }
 function switchOrganization(slug:string){
  if(slug===org||locked.current||!orgs.some(m=>m.slug===slug)||!canLeave())return
  // Unmount the prior screen before changing scope. A failed candidate leaves its root unchanged.
  screenGeneration.current++;loading.current=0;abortPending();setDirty(false);setTarget(undefined);setError('');setNote('');setSwitching(true)
  run(async()=>{try{await enter(slug,orgs)}catch(e){if(!(e instanceof Error&&e.name==='AbortError'))setError(wc(getLocale(),'switchFailed'));void revalidateAccess()}finally{setSwitching(false)}})
 }
 function retrySession(){run(async()=>{setCheckingAccess(true);try{await identify()}finally{setCheckingAccess(false)}})}
 useEffect(()=>{run(async()=>{try{await api('/api/csrf');try{await identify()}catch(e){if(!(e instanceof ApiError&&e.code==='denied'))throw e}}finally{setCheckingAccess(false)}})},[])
 useEffect(()=>{
  function warn(e:BeforeUnloadEvent){if(dirty){e.preventDefault();e.returnValue=''}}
  window.addEventListener('beforeunload',warn);return()=>window.removeEventListener('beforeunload',warn)
 },[dirty])
 const general=user?.profiles.find(p=>p.code===code&&p.schema===2)
 useEffect(()=>{document.title=(user?sectionTitle(tab)+' · '+user.organization:uiText("Вход"))+' | AXON CRM'},[user,tab,locale])
 function logout(){
  if(!canLeave())return
  run(async()=>{await api('/api/logout',{});clearWorkspace()})
 }
 return <div className={user?'ax-app ax-workspace':'ax-app ax-public'}>
 <a className="ax-skip" href="#ax-main">{uiText("Перейти к содержимому")}</a>
 {user&&<><Sidebar user={user} org={org} code={code} tab={tab} busy={commandBusy||switching} go={go} openDialogue={openDialogue}/>
   <Topbar user={user} orgs={orgs} org={org} code={code} busy={commandBusy||switching} switchOrg={switchOrganization} switchProfile={next=>go(tab,next)} logout={logout}/></>}
 <main className="ax-main" id="ax-main" tabIndex={-1}><div role="status" aria-live="polite" className={'ax-flash'+(busy?' ax-busy':'')}>{busy?uiText("Выполняем запрос…"):note}</div>
 {error&&<p className="error ax-error" role="alert">{error}</p>}
 <fieldset className="ax-body" disabled={busy}>
 {checkingAccess||switching?<div className="ax-access-state" role="status"><strong>{wc(locale,switching?'switching':'accessLoading')}</strong>{switching&&<p>{wc(locale,'switchExplain')}</p>}</div>:
 !user?<Login busy={busy} retrySession={error?retrySession:undefined} submit={data=>run(async()=>{await api('/api/login',data);await identify()})}/>:
 <section className="ax-screen" key={org+':'+tab+':'+code+':'+navEpoch}>
 <div className="ax-trail"><span className="ax-trail-mark" aria-hidden="true"/><span>{uiText("Рабочее пространство")}</span><span aria-hidden="true">/</span>
 <strong>{['dialogues','cases','customers','summary','inventory'].includes(tab)?uiText("Операции"):uiText("Управление")}</strong><span aria-hidden="true">/</span><span className="ax-current-section">{sectionTitle(tab)}</span>{dirty&&<span className="ax-dirty">{uiText("Есть несохранённые правки")}</span>}</div>
 {!code?<div className="panel"><h1>{wc(locale,'noProfile')}</h1><p>{wc(locale,'noProfileHint')}</p></div>:general&&tab==='process'?<p className="panel">{uiText("Профиль «")}{general.title}{uiText("» универсальной схемы v2 создан и опубликован конструктором AXON. Редактор воронки части 1 работает с профилями гостиницы и спортклуба; для этого профиля откройте «Путь гостя» и «Заявки».")}</p>
 :general&&tab==='guest'?<GuestIntake code={code} title={general.title} run={run} go={go}/>
 :tab==='inventory'&&code==='hotel'?<Inventory org={org} member={user.member} admin={user.role==='admin'}/>:tab==='process'?<Editor code={code} run={run} fetch={fetchScreen} dirty={dirty} setDirty={setDirty} note={setNote} go={go} locked={user.experiment?.interface}/>:tab==='guest'?<GuestForm arrival={user.arrival} code={code} run={run} fetch={fetchScreen} go={go}/>:tab==='summary'?<Summary code={code} role={user.role} run={run} fetch={fetchScreen} note={setNote} openQueue={openQueue}/>:tab==='channels'?<Channels code={code} profiles={user.profiles} run={run} fetch={fetchScreen} note={setNote}/>:tab==='dialogues'?<Dialogues user={user} org={org} code={code} run={run} note={setNote} openCase={openCase} initialChat={target?.kind==='dialogue'?target.id:undefined} consumed={consume}/>:tab==='customers'?<Customers run={run} fetch={fetchScreen} note={setNote} openCase={openCase}/>:tab==='team'?<Team org={org} run={run} fetch={fetchScreen}/>:<Cases code={code} user={user} run={run} fetch={fetchScreen} note={setNote} initialCase={target?.kind==='case'?target.id:undefined} consumed={consume} initialPreset={target?.kind==='preset'?target.preset:undefined} presetConsumed={consume} navigateCase={openCase} openDialogue={openDialogue}/>}
 </section>}
 </fieldset></main></div>
}
