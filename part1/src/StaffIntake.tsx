import {t as uiText} from './i18n/locale'
import {useState, useRef, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Run} from './shared'
import {focusSoon} from './focus'
import {IntakeFields} from './IntakeFields'
import {factsFromForm, SOURCES} from './staffIntakeRules'
import type {FormValues, IntakeField, IntakeRecord} from './staffIntakeRules'

type Found = {id: string, name: string, contact: string | null, cases: number}
export type Who = {kind: 'new', name: string, contact: string} | {kind: 'existing', id: string}
type Props = {code: string, run: Run, fetch: Run, note: (s: string) => void, done: (caseId: string) => Promise<void>, close: () => void}

/** A new customer typed in, or one found in the directory among the customers this member may see. */
function CustomerPicker({who, set, run}: {who: Who, set: (w: Who) => void, run: Run}) {
  const [query, setQuery] = useState('')
  const [found, setFound] = useState<Found[] | null>(null)
  async function lookup() {
    const q = query.trim()
    if (!q) throw Error(uiText("Введите имя или контакт клиента для поиска."))
    setFound((await api<{customers: Found[]}>(root + '/part1/customers?q=' + encodeURIComponent(q))).customers)
    set({kind: 'existing', id: ''})
  }
  return <>
    <div className="row" role="radiogroup" aria-label={uiText("Клиент")}>
      <label className="inline"><input type="radio" name="who" checked={who.kind === 'new'} onChange={() => set({kind: 'new', name: '', contact: ''})}/>{uiText("Новый клиент")}</label>
      <label className="inline"><input type="radio" name="who" checked={who.kind === 'existing'} onChange={() => set({kind: 'existing', id: ''})}/>{uiText("Клиент из справочника")}</label></div>
    {who.kind === 'new' ? <div className="row">
      <label>{uiText("Имя клиента")}<input value={who.name} maxLength={200} onChange={e => set({...who, name: e.target.value})}/></label>
      <label>{uiText("Контакт клиента")}<input value={who.contact} maxLength={100} onChange={e => set({...who, contact: e.target.value})}/></label></div>
    : <div className="stack-tight">
      <div className="row"><label>{uiText("Поиск клиента")}<input value={query} maxLength={100} placeholder={uiText("Имя или контакт")}
        onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); run(lookup) } }}/></label>
        <button type="button" onClick={() => run(lookup)}>{uiText("Найти клиента")}</button></div>
      {found && !found.length && <small>{uiText("Никого не нашли среди клиентов, доступных вашей роли.")}</small>}
      {found && found.length > 0 && <div role="radiogroup" aria-label={uiText("Найденные клиенты")}>{found.map(c =>
        <label key={c.id} className="inline"><input type="radio" name="customer" checked={who.id === c.id} onChange={() => set({kind: 'existing', id: c.id})}/>
          {c.name} · {c.contact ?? uiText("контакт скрыт")}{uiText(" · заявок: ")}{c.cases}</label>)}</div>}</div>}
  </>
}

function customerBody(who: Who) {
  if (who.kind === 'existing') {
    if (!who.id) throw Error(uiText("Выберите клиента из найденных."))
    return {id: who.id}
  }
  if (!who.name.trim()) throw Error(uiText("Укажите имя клиента."))
  return {name: who.name.trim(), ...(who.contact.trim() ? {contact: who.contact.trim()} : {})}
}

/** E01: an employee records a request taken by phone, at the desk or from a channel, for a new or an existing customer. */
export function StaffIntake({code, run, fetch, note, done, close}: Props) {
  const [fields, setFields] = useState<IntakeField[]>([])
  const [who, setWho] = useState<Who>({kind: 'new', name: '', contact: ''})
  const [source, setSource] = useState('phone')
  const [values, setValues] = useState<FormValues>({})
  const [comment, setComment] = useState('')
  const [duplicate, setDuplicate] = useState(false)
  const last = useRef<{body: string, id: string} | null>(null)
  const submitButton = useRef<HTMLButtonElement>(null)
  const confirmButton = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLFormElement>(null)
  useEffect(() => { focusSoon(() => panel.current?.querySelector<HTMLElement>('input')) }, [])
  useEffect(() => { fetch(async () => setFields((await api<{fields: IntakeField[]}>(root + '/part1/intake?profile=' + encodeURIComponent(code))).fields)) }, [code])
  useEffect(() => { if (duplicate) focusSoon(() => confirmButton.current) }, [duplicate])
  // A confirmation of a second open case belongs to that customer and source only.
  useEffect(() => setDuplicate(false), [who, source])

  async function send(allowDuplicate: boolean) {
    const {facts, error} = factsFromForm(fields, values)
    if (error) throw Error(error)
    const body = {profile: code, customer: customerBody(who), source, facts, comment: comment.trim(), ...(allowDuplicate ? {allow_duplicate: true} : {})}
    const key = JSON.stringify(body)
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try {
      const created = await api<IntakeRecord>(root + '/part1/intake', {...body, event_id: last.current.id})
      last.current = null; setDuplicate(false)
      note(uiText("Обращение создано и закреплено за вами. Подтверждения гостя у него нет."))
      await done(created.case_id)
    } catch (e) {
      if (e instanceof ApiError && e.code === 'open_case_exists') { setDuplicate(true); return }
      throw e
    }
  }
  function cancelDuplicate() { setDuplicate(false); focusSoon(() => submitButton.current) }

  return <form ref={panel} className="panel" aria-label={uiText("Новое обращение от имени клиента")}
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); if (duplicate) cancelDuplicate(); else close() } }}
    onSubmit={e => { e.preventDefault(); run(() => send(false)) }}>
    <div className="spread"><h2>{uiText("Новое обращение")}</h2><button type="button" onClick={close}>{uiText("Закрыть")}</button></div>
    <small>{uiText("Заявка создаётся от вашего имени, источник и автор записываются в историю. Это не подтверждение гостя: завершить сделку без подачи гостем сервер не даст.")}</small>
    <CustomerPicker who={who} set={setWho} run={run}/>
    <label>{uiText("Источник")}<select value={source} onChange={e => setSource(e.target.value)}>
      {Object.entries(SOURCES).map(([id, title]) => <option key={id} value={id}>{title}</option>)}</select></label>
    <IntakeFields fields={fields} values={values} set={setValues}/>
    <label>{uiText("Комментарий сотрудника")}<textarea maxLength={500} value={comment} onChange={e => setComment(e.target.value)}/></label>
    {duplicate ? <div className="confirm" role="alertdialog" aria-label={uiText("Уже есть открытая заявка")}>
      <b>{uiText("У этого клиента уже есть открытая заявка по этому профилю")}</b>
      <small>{uiText("Проверьте очередь. Если это действительно новое обращение, создайте ещё одну заявку. Escape — отменить.")}</small>
      <div className="row"><button type="button" className="primary" ref={confirmButton} onClick={() => run(() => send(true))}>{uiText("Создать ещё одну заявку")}</button>
        <button type="button" onClick={cancelDuplicate}>{uiText("Отменить")}</button></div></div>
    : <button className="primary" ref={submitButton}>{uiText("Создать обращение")}</button>}
  </form>
}
