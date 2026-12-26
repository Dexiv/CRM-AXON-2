import {useEffect,useRef,useState} from 'react'
import {api} from '../api'
import type {Notifications,User} from '../api'
import type {ChannelInfo} from '../channelRules'
import {t as uiText,formatDateTime,useLocale} from '../i18n/locale'
import type {Locale} from '../i18n/locale'
import {roles} from '../shared'
import type {Tab} from '../shared'
import {Glyph} from './Symbols'
import {permitted} from './navigation'
import {channelSnapshot,countsOf,taskSnapshot} from './workspaceRules'
import {wc} from './copy'

type Read<T>={phase:'idle'}|{phase:'loading'}|{phase:'error'}|{phase:'ready';value:T}
export function ChannelMetrics({channels,locale}:{channels:ChannelInfo[];locale:Locale}){
 const counts=countsOf(channels)
 return <><div className="ax-config-metrics"><article><span>{wc(locale,'configRecords')}</span><b>{counts.records}</b></article><article><span>{wc(locale,'configEnabled')}</span><b>{counts.enabled}</b></article><article className={counts.missing?'attention':''}><span>{wc(locale,'configMissing')}</span><b>{counts.missing}</b></article></div>
 {counts.limited>0&&<p className="ax-config-attention">{wc(locale,'configLimit')}: {counts.limited}</p>}
 <p className="ax-config-foot">{wc(locale,'configNote')}</p></>
}
export function WorkspaceCenter({user,org,code,busy,go,openDialogue}:{user:User;org:string;code:string;busy:boolean;go:(tab:Tab)=>boolean;openDialogue:(id:string)=>boolean}){
 const locale=useLocale(),[tasks,setTasks]=useState<Read<Notifications>>({phase:'idle'}),[config,setConfig]=useState<Read<ChannelInfo[]>>({phase:'idle'})
 const dialog=useRef<HTMLDialogElement>(null),trigger=useRef<HTMLButtonElement>(null),closer=useRef<HTMLButtonElement>(null),generation=useRef(0),navigating=useRef(false)
 const profile=user.profiles.find(p=>p.code===code),allowed=profile?permitted(user,code):[],isAdmin=user.role==='admin'&&!user.experiment&&!!profile
 const canTask=allowed.some(e=>e.id==='cases')
 const t=(k:Parameters<typeof wc>[1])=>wc(locale,k)
 async function read(){
  const ticket=++generation.current
  const base='/api/'+encodeURIComponent(org)
  const tasksRequest=canTask?(async()=>{setTasks({phase:'loading'});try{const r=await api<Notifications>(base+'/part1/notifications');if(!taskSnapshot(r))throw Error('shape');if(ticket===generation.current)setTasks({phase:'ready',value:r})}catch{if(ticket===generation.current)setTasks({phase:'error'})}})():Promise.resolve()
  const configRequest=isAdmin?(async()=>{setConfig({phase:'loading'});try{const r=await api<{channels:ChannelInfo[]}>(base+'/channels');if(!channelSnapshot(r.channels))throw Error('shape');if(ticket===generation.current)setConfig({phase:'ready',value:r.channels})}catch{if(ticket===generation.current)setConfig({phase:'error'})}})():Promise.resolve()
  await Promise.all([tasksRequest,configRequest])
 }
 function show(){if(busy||!dialog.current||dialog.current.open)return;navigating.current=false;dialog.current.showModal();closer.current?.focus({preventScroll:true});void read()}
 function close(){generation.current++;dialog.current?.close()}
 function jump(tab:Tab){if(go(tab)){navigating.current=true;close();requestAnimationFrame(()=>document.getElementById('ax-main')?.focus({preventScroll:true}))}}
 function transfer(id:string){if(openDialogue(id)){navigating.current=true;close();requestAnimationFrame(()=>document.getElementById('ax-main')?.focus({preventScroll:true}))}}
 useEffect(()=>()=>{generation.current++},[])
 return <div className="ax-center-wrap"><button type="button" ref={trigger} className="ax-center-trigger" disabled={busy} aria-haspopup="dialog" onClick={show}><Glyph id="layers" size={18}/>{t('overview')}<Glyph id="arrow" size={15}/></button>
 <dialog ref={dialog} className="ax-center-dialog" aria-labelledby="ax-center-title" onCancel={e=>{e.preventDefault();close()}} onClose={()=>{if(!navigating.current)trigger.current?.focus({preventScroll:true})}}><div className="ax-center-head"><div><span className="ax-eyebrow">{t('overviewKicker')}</span><h2 id="ax-center-title">{t('overview')}</h2><p>{t('overviewIntro')}</p></div><button ref={closer} type="button" className="ax-icon-btn" aria-label={uiText('Закрыть')} onClick={close}><Glyph id="close"/></button></div>
 <div className="ax-context-cards"><article><small>{uiText('Организация')}</small><strong>{user.organization}</strong></article><article><small>{uiText('Роль')}</small><strong>{roles[user.role]}</strong></article><article><small>{t('selectedProfile')}</small><strong>{profile?.title??t('noProfile')}</strong>{profile&&<span>{t(profile.schema===2?'generalProfile':'adapterProfile')}</span>}</article></div>
 <p className="ax-center-copy">{t('roleScope')} {t('scopedProfile')}</p>
 {canTask&&<section aria-labelledby="ax-center-task-title" className="ax-center-block"><div className="ax-center-section-head"><h3 id="ax-center-task-title">{t('taskTitle')}</h3><button type="button" onClick={()=>void read()}>{t('refresh')}</button></div><p className="ax-center-copy">{t('taskAllProfiles')}</p>
  {tasks.phase==='loading'||tasks.phase==='idle'?<p role="status">{t('taskLoad')}</p>:tasks.phase==='error'?<p role="alert" className="ax-config-attention">{t('taskError')}</p>:<>
   <div className="ax-config-metrics ax-task-metrics"><article><span>{t('tasksAssigned')}</span><b>{tasks.value.assigned}</b></article><article className={tasks.value.overdue?'attention':''}><span>{t('tasksLate')}</span><b>{tasks.value.overdue}</b></article></div>
   <button type="button" className="ax-center-action" onClick={()=>jump('cases')}>{t('openCurrentQueue')} · {profile?.title??'—'}<Glyph id="arrow" size={17}/></button>
   <details><summary>{t('tasksTransferred')} · {tasks.value.handed.length}</summary>{!tasks.value.handed.length?<p className="ax-center-copy">{t('noTransfers')}</p>:<ul className="ax-center-transfers">{tasks.value.handed.map(h=><li key={h.chat_id+h.created_at}><div><strong>{h.by??'—'} · #{h.chat_id.slice(0,8)}</strong><small>{formatDateTime(h.created_at,{dateStyle:'short',timeStyle:'short'},locale)} · {uiText('Заявки')}: {h.cases}</small></div><button type="button" onClick={()=>transfer(h.chat_id)}>{t('openTransfer')}</button></li>)}</ul>}</details>
  </>}
 </section>}
 {isAdmin&&<section className="ax-center-block" aria-labelledby="ax-center-config-title"><div className="ax-center-section-head"><h3 id="ax-center-config-title">{t('configTitle')}</h3>{!canTask&&<button type="button" onClick={()=>void read()}>{t('refresh')}</button>}</div>
 {config.phase==='loading'||config.phase==='idle'?<p role="status">{t('configLoad')}</p>:config.phase==='error'?<p role="alert" className="ax-config-attention">{t('configError')}</p>:<ChannelMetrics channels={config.value} locale={locale}/>}
 <button type="button" className="ax-center-action" onClick={()=>jump('channels')}>{uiText('Каналы')}<Glyph id="arrow" size={17}/></button></section>}
 {(['Операции','Управление'] as const).map(area=>{const entries=allowed.filter(e=>e.area===area);return entries.length>0&&<section key={area} className="ax-center-block"><h3>{uiText(area)}</h3><div className="ax-center-entry-grid">{entries.map(e=><button type="button" key={e.id} onClick={()=>jump(e.id)}><Glyph id={e.id}/><span><strong>{e.label}</strong><small>{e.hint}</small></span><Glyph id="arrow" size={15}/></button>)}</div></section>})}
 </dialog></div>
}

