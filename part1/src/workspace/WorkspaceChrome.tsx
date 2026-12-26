import {t as uiText} from '../i18n/locale'
import {LocalePicker} from '../i18n/LocalePicker'
import {useEffect, useRef, useState} from 'react'
import type {Membership, User} from '../api'
import {roles} from '../shared'
import type {Tab} from '../shared'
import {STAND} from '../build'
import {Glyph, Signature} from './Symbols'

import {findSections, permitted} from './navigation'
import {WorkspaceCenter} from './WorkspaceCenter'
export {sectionTitle} from './navigation'

function nomadCase(org:string){return STAND&&org==='nomad-lab'}
export function Sidebar({user,org,code,tab,busy,go,openDialogue}:{user:User;org:string;code:string;tab:Tab;busy:boolean;go:(tab:Tab)=>boolean;openDialogue:(id:string)=>boolean}){
 const allowed=user.profiles.some(p=>p.code===code)?permitted(user,code):[]
 const dialog=useRef<HTMLDialogElement>(null)
 const field=useRef<HTMLInputElement>(null)
 const [query,setQuery]=useState('')
 const opener=useRef<HTMLElement|null>(null)
 const moving=useRef(false)
 const trigger=useRef<HTMLButtonElement>(null)
 const [shortcut]=useState(()=>/Mac|iPhone|iPad/i.test(navigator.platform)?'⌘ K':'Ctrl K')
 function show(){
   if(busy||!dialog.current||dialog.current.open)return
   opener.current=document.activeElement instanceof HTMLElement?document.activeElement:null
   moving.current=false;setQuery('');dialog.current.showModal();field.current?.focus()
 }
 useEffect(()=>{
  function onKey(e:KeyboardEvent){
   if(!(e.ctrlKey||e.metaKey)||e.altKey||e.shiftKey||e.key.toLowerCase()!=='k'||busy||e.repeat||dialog.current?.open)return
   if(e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable=true],dialog,[role=alertdialog],[role=dialog]'))return
   e.preventDefault();show()
  }
  window.addEventListener('keydown',onKey);return()=>window.removeEventListener('keydown',onKey)
 },[busy])
 const matches=findSections(allowed,query)
 function jump(next:Tab){
  if(busy)return
  if(!go(next))return
  moving.current=true;dialog.current?.close()
  requestAnimationFrame(()=>document.getElementById('ax-main')?.focus({preventScroll:false}))
 }
 return <div className="ax-sidebar">
   <div className="ax-rail-top"><Signature/><button className="ax-jump-trigger" ref={trigger} disabled={busy} onClick={show} aria-haspopup="dialog" aria-label={uiText("Найти раздел")}>
     <Glyph id="search" size={17}/><span>{uiText("Найти раздел")}</span><kbd aria-hidden="true">{shortcut}</kbd>
   </button></div>
   {!user.experiment&&<WorkspaceCenter key={org+':'+user.member} user={user} org={org} code={code} busy={busy} go={go} openDialogue={openDialogue}/>}
   <nav className="ax-nav" aria-label={uiText("Основные разделы")}>
    {(['Операции','Управление'] as const).map(area=>{
     const group=allowed.filter(e=>e.area===area)
     return group.length>0&&<div key={area} className="ax-nav-group">
      <p className="ax-nav-label">{uiText(area)}</p>
      {group.map(e=><button className="ax-nav-item" type="button" key={e.id} disabled={busy} aria-pressed={tab===e.id}
       aria-current={tab===e.id?'page':undefined} onClick={()=>go(e.id)}>
        <Glyph id={e.id} size={19}/><span>{e.label}</span></button>)}
     </div>
    })}
   </nav>
   <div className="ax-rail-foot"><span className="ax-rail-rule"/><span className="ax-rail-caption">{nomadCase(org)?uiText("Демонстрационный кейс"):uiText("Рабочая среда")}</span>
    <strong>{nomadCase(org)?'Nomad Camp':user.organization}</strong>
    <small>{nomadCase(org)?uiText("Кажы-Сай · Иссык-Куль"):STAND?uiText("Учебный стенд"):'AXON CRM'}</small>
   </div>
   <dialog ref={dialog} className="ax-jump" aria-labelledby="ax-jump-title" onClick={e=>{if(e.target===e.currentTarget){
    const r=e.currentTarget.getBoundingClientRect()
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)e.currentTarget.close()
   }}} onKeyDown={e=>{if(e.key==='Escape'){e.preventDefault();e.stopPropagation();e.currentTarget.close()}}}
   onClose={()=>{setQuery('');if(!moving.current)(opener.current?.isConnected?opener.current:trigger.current)?.focus({preventScroll:true});opener.current=null}}>
    <div className="ax-jump-head"><div><span className="ax-eyebrow">{uiText("Навигация")}</span><h2 id="ax-jump-title">{uiText("Быстрый переход")}</h2></div>
     <button type="button" className="ax-icon-btn" aria-label={uiText("Закрыть поиск раздела")} onClick={()=>dialog.current?.close()}><Glyph id="close"/></button></div>
    <div className="ax-search-box"><Glyph id="search"/><input ref={field} type="search" value={query} aria-label={uiText("Поиск по разделам")} placeholder={uiText("Название или задача")} onChange={e=>setQuery(e.target.value)}
     onKeyDown={e=>{if(e.key==='Enter'&&matches.length===1){e.preventDefault();jump(matches[0].id)}else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();const rows=dialog.current?.querySelectorAll<HTMLButtonElement>('.ax-jump-list button');if(rows?.length)rows[e.key==='ArrowDown'?0:rows.length-1].focus({preventScroll:false})}}}/></div>
    {matches.length>0?<ul className="ax-jump-list" onKeyDown={ev=>{if(ev.key!=='ArrowDown'&&ev.key!=='ArrowUp')return;const buttons=Array.from(ev.currentTarget.querySelectorAll('button'));const i=buttons.indexOf(document.activeElement as HTMLButtonElement);if(i<0)return;ev.preventDefault();const next=i+(ev.key==='ArrowDown'?1:-1);if(next<0||next>=buttons.length)field.current?.focus();else buttons[next].focus()}}>{matches.map(e=><li key={e.id}><button type="button" disabled={busy} onClick={()=>jump(e.id)}><Glyph id={e.id}/><span><strong>{e.label}</strong><small>{e.hint}</small></span><Glyph id="arrow" size={17}/></button></li>)}</ul>:
     <p className="ax-no-match">{uiText("Такого раздела нет. Попробуйте другое слово.")}</p>}
   </dialog>
 </div>
}

export function Topbar({user,orgs,org,code,busy,switchOrg,switchProfile,logout}:{user:User;orgs:Membership[];org:string;code:string;busy:boolean;switchOrg:(s:string)=>void;switchProfile:(s:string)=>void;logout:()=>void}){
 return <header className="ax-topbar">
   <div className="ax-context">
   {orgs.length>1?<label className="ax-switch"><span>{uiText("Организация")}</span><select disabled={busy} aria-label={uiText("Организация")} value={org} onChange={e=>switchOrg(e.target.value)}>
     {orgs.map(m=><option key={m.slug} value={m.slug}>{m.name} · {roles[m.role]}</option>)}</select></label>:
     <div className="ax-switch"><span>{uiText("Организация")}</span><strong>{user.organization}</strong></div>}
   <label className="ax-switch"><span>{uiText("Профиль")}</span><select disabled={busy} aria-label={uiText("Профиль")} value={code} onChange={e=>switchProfile(e.target.value)}>
    {!user.profiles.length&&<option value="">—</option>}{user.profiles.map(p=><option key={p.code} value={p.code}>{p.title}</option>)}</select></label>
   </div><div className="ax-account"><LocalePicker disabled={busy}/>
    <span className="ax-avatar" aria-hidden="true">{(user.name||roles[user.role]).trim().slice(0,1).toLocaleUpperCase('ru')}</span>
    <div className="ax-identity">{user.name&&<strong>{user.name}</strong>}<small>{roles[user.role]}</small></div>
    <button className="ax-exit" type="button" disabled={busy} onClick={logout} aria-label={uiText("Выйти")} title={uiText("Выйти")}><Glyph id="logout" size={18}/><span>{uiText("Выйти")}</span></button>
   </div>
 </header>
}
