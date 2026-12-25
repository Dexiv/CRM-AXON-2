import {useState, useRef, useEffect} from 'react'
import {focusSoon} from './focus'
import {api, ApiError, root} from './api'
import type {Run} from './shared'

/** `version` comes only with an editable entry: it is a digest of the contact too. */
export type DirectoryEntry = {id: string, name: string, contact: string | null, contact_visible: boolean, cases: number, version: string | null, editable: boolean}
type Props = {run: Run, fetch: Run, note: (s: string) => void}

function Editor({entry, run, note, saved, close}: {entry: DirectoryEntry, run: Run, note: (s: string) => void, saved: (e: DirectoryEntry) => void, close: () => void}) {
  const [name, setName] = useState(entry.name)
  const [contact, setContact] = useState(entry.contact ?? '')
  const first = useRef<HTMLInputElement>(null)
  useEffect(() => { setName(entry.name); setContact(entry.contact ?? ''); focusSoon(() => first.current) }, [entry])
  async function save() {
    const url = root + '/part1/customers/' + entry.id
    try {
      saved(await api<DirectoryEntry>(url, {name: name.trim(), contact: contact.trim() || null, expected: entry.version}))
      note('Данные клиента сохранены.'); close()
    } catch (e) {
      // A stale version: show what is stored now and keep the editor open for a deliberate retry.
      if (e instanceof ApiError && e.code === 'stale_customer') saved(await api<DirectoryEntry>(url))
      throw e
    }
  }
  return <form className="confirm" aria-label={'Редактор клиента ' + entry.name}
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}
    onSubmit={e => { e.preventDefault(); run(save) }}>
    <label>Имя клиента<input ref={first} required maxLength={200} value={name} onChange={e => setName(e.target.value)}/></label>
    <label>Общий контакт клиента<input maxLength={100} value={contact} onChange={e => setContact(e.target.value)}/></label>
    <small>Пустое поле удаляет общий контакт. Контакт, указанный в принятой заявке, не меняется. Escape — закрыть без сохранения.</small>
    <div className="row"><button className="primary" disabled={!name.trim()}>Сохранить</button><button type="button" onClick={close}>Отменить</button></div>
  </form>
}

/** E04: the customer directory. Contacts appear only where the server's contact rule allows it for this member. */
export function Customers({run, fetch, note}: Props) {
  const [items, setItems] = useState<DirectoryEntry[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [draft, type] = useState('')
  const [search, setSearch] = useState('')
  const [loaded, setLoaded] = useState(false)
  const [editing, setEditing] = useState<string>()
  const opener = useRef<HTMLElement | null>(null)
  const url = (after?: string) => root + '/part1/customers?' + new URLSearchParams({...(search ? {q: search} : {}), ...(after ? {after} : {})})
  async function load() { const page = await api<{customers: DirectoryEntry[], next: string | null}>(url()); setItems(page.customers); setNext(page.next); setLoaded(true) }
  async function more() { if (!next) return; const page = await api<{customers: DirectoryEntry[], next: string | null}>(url(next)); setItems(l => [...l, ...page.customers]); setNext(page.next) }
  useEffect(() => { setEditing(undefined); fetch(load) }, [search])
  function close() { setEditing(undefined); focusSoon(() => opener.current) }
  const replace = (e: DirectoryEntry) => setItems(list => list.map(x => x.id === e.id ? e : x))
  return <section className="stack" aria-label="Справочник клиентов">
    <h1>Клиенты</h1>
    <p>Контакт виден администратору и сотруднику, которому назначены все заявки клиента; так же сервер решает, кто может его изменить.</p>
    <form className="row" onSubmit={e => { e.preventDefault(); setSearch(draft.trim()) }}>
      <input aria-label="Поиск клиента" placeholder="Имя клиента или контакт" maxLength={100} value={draft} onChange={e => type(e.target.value)}/>
      <button>Найти</button>{search && <button type="button" onClick={() => { type(''); setSearch('') }}>Сбросить</button>}</form>
    <div className="panel">
      {loaded && !items.length && <p>{search ? 'Совпадений нет. Сбросьте поиск.' : 'Клиентов, доступных вашей роли, пока нет. Они появляются вместе с заявками.'}</p>}
      {items.map(c => <div key={c.id} className="stack-tight">
        <div className="line"><div><b>{c.name}</b>
          <small>{c.contact_visible ? 'Контакт: ' + c.contact : 'Контакт скрыт или не указан'} · доступных заявок: {c.cases}</small></div>
          {c.editable && <button aria-label={'Изменить клиента ' + c.name} aria-expanded={editing === c.id}
            onClick={e => { opener.current = e.currentTarget; setEditing(c.id) }}>Изменить</button>}</div>
        {editing === c.id && <Editor entry={c} run={run} note={note} saved={replace} close={close}/>}</div>)}
      {next && <button onClick={() => run(more)}>Показать ещё</button>}
    </div>
  </section>
}
