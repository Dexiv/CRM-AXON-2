import {t as uiText,useLocale} from './i18n/locale'
import {useState,useRef,useEffect} from 'react'
import {focusSoon} from './focus'
import {api,ApiError,root} from './api'
import type {Role} from './api'
import {roles} from './shared'
import type {Run} from './shared'
import {actionsFor,inviteCommand,memberState,safeTeamCommand,teamMembersValid} from './teamRules'
import type {TeamAction,TeamMember} from './teamRules'
import {wc} from './workspace/copy'

type Outcome={member:string;error?:string;command?:string}
type ListResponse={members:TeamMember[];active_admins:number;writable?:boolean}

/** Membership never changes here. The table-owner operator applies a separately checked command. */
function CommandCopy({command}:{command:string}){
 const locale=useLocale(),[copied,setCopied]=useState<'idle'|'done'|'manual'>('idle'),box=useRef<HTMLElement>(null)
 useEffect(()=>setCopied('idle'),[command])
 async function copy(){
  if(!safeTeamCommand(command)){setCopied('manual');return}
  try{await navigator.clipboard.writeText(command);setCopied('done')}
  catch{
   const el=box.current,selection=window.getSelection()
   if(el&&selection){const range=document.createRange();range.selectNodeContents(el);selection.removeAllRanges();selection.addRange(range)}
   setCopied('manual')
  }
 }
 return <div className="ax-team-command"><code ref={box}>{command}</code>{safeTeamCommand(command)&&<button type="button" onClick={()=>void copy()}>{wc(locale,'copy')}</button>}<small role="status">{copied==='done'?wc(locale,'copied'):copied==='manual'?wc(locale,'copyFallback'):''}</small></div>
}
export function Team({org,run,fetch}:{org:string;run:Run;fetch:Run}){
 const locale=useLocale(),t=(key:Parameters<typeof wc>[1])=>wc(locale,key)
 const [members,setMembers]=useState<TeamMember[]>([]),[admins,setAdmins]=useState(0),[state,setState]=useState<'loading'|'ready'|'error'>('loading')
 const [outcome,setOutcome]=useState<Outcome>(),[login,setLogin]=useState(''),[role,setRole]=useState<Role>('employee')
 const [query,setQuery]=useState(''),[roleFilter,setRoleFilter]=useState<'all'|Role>('all'),[statusFilter,setStatusFilter]=useState<'all'|'active'|'other'>('all')
 const opener=useRef<HTMLButtonElement|null>(null),panel=useRef<HTMLDivElement>(null),turn=useRef(0)
 async function load(){
  const ticket=++turn.current;setState('loading');setOutcome(undefined)
  try{const r=await api<ListResponse>(root+'/part1/members')
   if(!teamMembersValid(r.members,r.active_admins)||r.writable===true)throw Error('unexpected registry')
   if(ticket===turn.current){setMembers(r.members);setAdmins(r.active_admins);setState('ready')}
  }catch(e){if(ticket===turn.current){setState('error');setMembers([]);if(e instanceof ApiError&&e.code==='denied')throw e}}
 }
 useEffect(()=>{fetch(load);return()=>{turn.current++}},[])
 useEffect(()=>{if(outcome)focusSoon(()=>panel.current)},[outcome])
 async function check(m:TeamMember,a:TeamAction){
  setOutcome(undefined)
  try{
   const r=await api<{allowed:boolean;applied:boolean;command:string}>(root+'/part1/members/check',{member:m.id,action:a.action,...(a.role?{role:a.role}:{})})
   if(r.allowed!==true||r.applied!==false||typeof r.command!=='string')throw Error(t('teamError'))
   setOutcome({member:m.id,command:r.command})
  }catch(e){
   if(e instanceof ApiError&&e.code!=='denied'&&e.code!=='not_found'){setOutcome({member:m.id,error:e.message});return}
   throw e
  }
 }
 function close(){setOutcome(undefined);focusSoon(()=>opener.current)}
 const invite=inviteCommand(org,login.trim(),role),active=members.filter(m=>m.enabled&&m.active).length
 const results=members.filter(m=>m.name.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase())&&(roleFilter==='all'||m.role===roleFilter)&&(statusFilter==='all'||(statusFilter==='active')===(m.enabled&&m.active)))
 return <section className="stack ax-team-page" aria-label={uiText('Команда')}>
  <div className="spread"><h1>{uiText('Команда')}</h1><button type="button" onClick={()=>run(load)}>{t('refresh')}</button></div>
  <div className="panel ax-team-overview"><span className="ax-eyebrow">{t('teamReadOnly')}</span><p>{t('teamIntro')}</p>
  {state==='loading'?<p role="status">{t('teamLoad')}</p>:state==='error'?<p role="alert" className="ax-config-attention">{t('teamError')}</p>:<><div className="ax-config-metrics">
    <article><span>{t('teamAll')}</span><b>{members.length}</b></article><article><span>{t('teamActive')}</span><b>{active}</b></article><article><span>{t('teamAdmins')}</span><b>{admins}</b></article><article><span>{t('teamOther')}</span><b>{members.length-active}</b></article></div>
    <p className="ax-config-foot">{uiText('Активных администраторов: ')}{admins}{uiText('. Организация не может остаться без активного администратора — это правило проверяет сервер.')}</p></>}
  <div className="ax-team-roles"><p>{t('teamRoleAdmin')}</p><p>{t('teamRoleEmployee')}</p></div>
  <p className="ax-config-foot">{uiText('Веб-приложение работает под ролью базы данных, которой разрешено только читать реестр участников. Изменение применяет оператор сервера командой ')}<code>team_admin.py</code>{uiText(': она проверяет то же правило под блокировкой и записывает журнал.')}</p></div>
  {state==='ready'&&<section className="panel ax-team-roster" aria-label={uiText('Команда')}><div className="ax-team-filters">
    <label>{t('teamSearch')}<input type="search" value={query} onChange={e=>{setQuery(e.target.value);setOutcome(undefined)}}/></label>
    <label>{t('teamRoleFilter')}<select aria-label={t('teamRoleFilter')} value={roleFilter} onChange={e=>{setRoleFilter(e.target.value as 'all'|Role);setOutcome(undefined)}}><option value="all">{t('teamAllRoles')}</option><option value="employee">{roles.employee}</option><option value="admin">{roles.admin}</option></select></label>
    <label>{t('teamStatus')}<select aria-label={t('teamStatus')} value={statusFilter} onChange={e=>{setStatusFilter(e.target.value as 'all'|'active'|'other');setOutcome(undefined)}}><option value="all">{t('teamAllStates')}</option><option value="active">{t('teamActiveFilter')}</option><option value="other">{t('teamOtherFilter')}</option></select></label>
    <span className="ax-config-state disabled">{results.length} / {members.length}</span>
  </div>
  {!results.length&&<p className="ax-config-foot">{t('teamEmpty')}</p>}
  {results.map(m=><div key={m.id} className="stack-tight"><div className="line"><div><b>{m.name}{m.me?uiText(' · вы'):''}</b><small>{roles[m.role]} · {memberState(m)}</small></div>
    <div className="row">{actionsFor(m).map(a=><button key={a.action} aria-label={a.label+': '+m.name} onClick={e=>{opener.current=e.currentTarget;run(()=>check(m,a))}}>{a.label}</button>)}</div></div>
    {outcome?.member===m.id&&<div ref={panel} tabIndex={-1} className="confirm" role={outcome.error?'alert':'status'} aria-label={uiText('Результат проверки изменения')} onKeyDown={e=>{if(e.key==='Escape'){e.preventDefault();close()}}}>
    {outcome.error?<b className="bad">{outcome.error}</b>:<><b>{t('teamChecked')}</b><small>{uiText('Изменение допустимо. Выполните на сервере:')}</small><CommandCopy command={outcome.command??''}/></>}
    <button type="button" onClick={close}>{uiText('Закрыть')}</button></div>}</div>)}</section>}
  <form className="panel" aria-label={uiText('Пригласить участника')} onSubmit={e=>e.preventDefault()}>
    <h2>{uiText('Пригласить участника')}</h2><p className="ax-config-foot">{t('teamIntro')}</p>
    <div className="row"><label>{uiText('Учётная запись')}<input value={login} maxLength={150} spellCheck={false} onChange={e=>setLogin(e.target.value)}/></label>
    <label>{uiText('Роль')}<select aria-label={uiText('Роль')} value={role} onChange={e=>setRole(e.target.value as Role)}><option value="employee">{roles.employee}</option><option value="admin">{roles.admin}</option></select></label></div>
    {login.trim()&&(invite?<><small>{t('invitePassword')}</small><CommandCopy command={invite}/></>:<small className="bad">{uiText('Учётная запись: латинские буквы, цифры и знаки _ . @ + -, до 150 символов.')}</small>)}
  </form>
 </section>
}
