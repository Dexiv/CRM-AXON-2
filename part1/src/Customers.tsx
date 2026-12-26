import {t as uiText,useLocale} from './i18n/locale'
import {useState, useRef, useEffect} from 'react'
import {focusSoon} from './focus'
import {api, ApiError, root} from './api'
import {CustomerCard} from './CustomerCard'
import {customerText} from './customerCopy'
import type {Run} from './shared'

/** version comes only with an editable entry: it is a digest of the contact too. */
export type DirectoryEntry = {id: string, name: string, contact: string | null, contact_visible: boolean, cases: number, version: string | null, editable: boolean}
type Props = {run: Run, fetch: Run, note: (s: string) => void, openCase: (id:string,profile?:string)=>void}
const accessLost=(e:unknown)=>e instanceof ApiError&&['denied','not_found','contact_restricted'].includes(e.code)

function Editor({entry, run, note, saved, revoked, close}: {entry: DirectoryEntry, run: Run, note: (s: string) => void, saved: (e: DirectoryEntry) => void, revoked:()=>void, close: () => void}) {
  const locale=useLocale(), t=(key:Parameters<typeof customerText>[0])=>customerText(key,locale)
  const [name, setName] = useState(entry.name)
  const [contact, setContact] = useState(entry.contact ?? '')
  const [conflict,setConflict]=useState<DirectoryEntry>()
  const first = useRef<HTMLInputElement>(null)
  useEffect(() => {focusSoon(() => first.current)}, [entry.id])
  async function save() {
    if(conflict||!entry.editable||!entry.version)return
    const url = root + '/part1/customers/' + entry.id
    try {
      saved(await api<DirectoryEntry>(url, {name: name.trim(), contact: contact.trim() || null, expected: entry.version}))
      note(uiText("Данные клиента сохранены.")); close()
    } catch (e) {
      // Refresh the committed record, but never replace the user's unsaved draft
      // or silently retry with the new version. The next write requires a decision.
      if (e instanceof ApiError && e.code === 'stale_customer') {
        try {
          const stored=await api<DirectoryEntry>(url)
          if(!stored.editable||!stored.version){revoked();return}
          saved(stored);setConflict(stored)
          return
        }catch(refreshError){if(accessLost(refreshError))revoked();throw refreshError}
      }
      if(accessLost(e))revoked()
      throw e
    }
  }
  return <form className="confirm" aria-label={uiText("Редактор клиента ") + entry.name}
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}
    onSubmit={e => { e.preventDefault(); run(save) }}>
    <label>{uiText("Имя клиента")}<input ref={first} required maxLength={200} value={name} onChange={e => setName(e.target.value)}/></label>
    <label>{uiText("Общий контакт клиента")}<input maxLength={100} value={contact} onChange={e => setContact(e.target.value)}/></label>
    <small>{uiText("Пустое поле удаляет общий контакт. Контакт, указанный в принятой заявке, не меняется. Escape — закрыть без сохранения.")}</small>
    {conflict&&<div className="stack-tight" role="alert">
      <b>{t('conflict')}</b>
      <div className="line"><small>{t('stored')}:</small><div>{conflict.name}<small>{conflict.contact_visible&&conflict.contact?conflict.contact:uiText("Контакт скрыт или не указан")}</small></div></div>
      <div className="row"><button type="button" onClick={()=>{setName(conflict.name);setContact(conflict.contact??'');setConflict(undefined);focusSoon(()=>first.current)}}>{t('useStored')}</button>
      <button type="button" onClick={()=>{setConflict(undefined);note(t('acceptDraft'));focusSoon(()=>first.current)}}>{t('keepMine')}</button></div>
    </div>}
    <div className="row"><button className="primary" disabled={!name.trim()||!!conflict||!entry.editable}>{uiText("Сохранить")}</button><button type="button" onClick={close}>{uiText("Отменить")}</button></div>
  </form>
}

/** E04: the directory and the existing authorized customer history are one workflow.
 *  Contacts/versions are never retained when the member loses permission. */
export function Customers({run, fetch, note, openCase}: Props) {
  const locale=useLocale(),t=(key:Parameters<typeof customerText>[0])=>customerText(key,locale)
  const [items, setItems] = useState<DirectoryEntry[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [draft, type] = useState('')
  const [search, setSearch] = useState('')
  const [state, setState] = useState<'loading'|'ready'|'error'>('loading')
  const [editing, setEditing] = useState<string>()
  const [history,setHistory]=useState<string>()
  const opener = useRef<HTMLElement | null>(null)
  const historyOpener=useRef<HTMLElement|null>(null)
  const request=useRef(0)
  const scope=root
  const url = (after?: string) => scope + '/part1/customers?' + new URLSearchParams({...(search ? {q: search} : {}), ...(after ? {after} : {})})
  async function load() {
    const ticket=++request.current
    setItems([]);setNext(null);setState('loading')
    try {
      const page = await api<{customers: DirectoryEntry[], next: string | null}>(url())
      if(ticket===request.current){setItems(page.customers);setNext(page.next);setState('ready')}
    }catch(e){if(ticket===request.current){setItems([]);setNext(null);setState('error');setHistory(undefined);setEditing(undefined);throw e}}
  }
  async function more() {
    if (!next||state!=='ready') return
    const ticket=request.current
    try {
      const page = await api<{customers: DirectoryEntry[], next: string | null}>(url(next))
      if(ticket===request.current){setItems(l => [...l, ...page.customers.filter(c=>!l.some(x=>x.id===c.id))]);setNext(page.next)}
    }catch(e){if(ticket===request.current){if(accessLost(e)){setItems([]);setNext(null);setState('error');setEditing(undefined);setHistory(undefined)}throw e}}
  }
  useEffect(() => { setEditing(undefined);setHistory(undefined);fetch(load);return()=>{request.current++} }, [scope,search])
  function close() { setEditing(undefined); focusSoon(() => opener.current) }
  function closeHistory(){setHistory(undefined);focusSoon(()=>historyOpener.current)}
  useEffect(()=>{if(history)focusSoon(()=>document.getElementById("directory-history-title"))},[history])
  const replace = (e: DirectoryEntry) => setItems(list => list.map(x => x.id === e.id ? e : x))
  function revoke(id:string){
    setItems(list=>list.map(c=>c.id===id?{...c,contact:null,contact_visible:false,version:null,editable:false}:c))
    setEditing(undefined);setHistory(undefined);note(t('accessChanged'))
    fetch(load)
  }
  return <section className="stack customer-directory" aria-label={uiText("Справочник клиентов")}>
    <h1>{uiText("Клиенты")}</h1>
    <p>{uiText("Контакт виден администратору и сотруднику, которому назначены все заявки клиента; так же сервер решает, кто может его изменить.")}</p>
    <p>{t('routeHint')}</p>
    <form className="row" onSubmit={e => { e.preventDefault(); const value=draft.trim();if(value===search){setEditing(undefined);setHistory(undefined);fetch(load)}else setSearch(value) }}>
      <input aria-label={uiText("Поиск клиента")} placeholder={uiText("Имя клиента или контакт")} maxLength={100} value={draft} onChange={e => type(e.target.value)}/>
      <button>{uiText("Найти")}</button>{search && <button type="button" onClick={() => { type(''); setSearch('') }}>{uiText("Сбросить")}</button>}
      <button type="button" onClick={()=>{setEditing(undefined);setHistory(undefined);fetch(load)}}>{t('refresh')}</button></form>
    <div className="panel">
      {state==='loading'&&<p role="status">{uiText("Загрузка…")}</p>}
      {state==='error'&&<div role="status" className="stack-tight"><p>{t('failed')}</p><button type="button" onClick={()=>fetch(load)}>{t('retry')}</button></div>}
      {state==='ready' && !items.length && <p>{search ? uiText("Совпадений нет. Сбросьте поиск.") : uiText("Клиентов, доступных вашей роли, пока нет. Они появляются вместе с заявками.")}</p>}
      {items.map(c => <div key={c.id} className="stack-tight">
        <div className="line"><div><b>{c.name}</b>
          <small>{c.contact_visible ? uiText("Контакт: ") + c.contact : uiText("Контакт скрыт или не указан")}{uiText(" · доступных заявок: ")}{c.cases}</small></div>
          <div className="row">
            <button type="button" aria-label={t('historyFor')+' '+c.name} aria-expanded={history===c.id}
              onClick={e=>{historyOpener.current=e.currentTarget;setHistory(history===c.id?undefined:c.id)}}>{t('history')}</button>
            {c.editable && <button aria-label={uiText("Изменить клиента ") + c.name} aria-expanded={editing === c.id}
              onClick={e => { opener.current = e.currentTarget; setEditing(c.id) }}>{uiText("Изменить")}</button>}
          </div></div>
        {editing === c.id && c.editable && <Editor entry={c} run={run} note={note} saved={replace} revoked={()=>revoke(c.id)} close={close}/>}
        {history===c.id&&<CustomerCard key={scope+c.id} id={c.id} stamp={c.version??''} headingId="directory-history-title" fetch={fetch} run={run} close={closeHistory}
          open={async row=>{openCase(row.id,row.profile)}}/>}</div>)}
      {next && <button onClick={() => run(more)}>{uiText("Показать ещё")}</button>}
    </div>
  </section>
}
