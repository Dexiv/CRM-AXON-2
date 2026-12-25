import {useState, useRef, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Run} from './shared'
import {focusSoon} from './focus'
import {IntakeFields} from './IntakeFields'
import {factsFromForm, formFromFacts, intakeStatus} from './staffIntakeRules'
import type {Facts, FormValues, IntakeField, IntakeRecord as Record_} from './staffIntakeRules'
import {when} from './serviceRecords'

type Props = {caseId: string, run: Run, fetch: Run, note: (s: string) => void}
type Staff = Extract<Record_, {staff: true}>
const KINDS = {created: 'Создано', amended: 'Исправлено', submitted: 'Подано заново'}

function FactList({facts, fields}: {facts: Facts, fields: IntakeField[]}) {
  const titles = Object.fromEntries(fields.map(f => [f.id, f.title]))
  const lines = Object.entries(facts)
  if (!lines.length) return <small>Данные не внесены.</small>
  return <>{lines.map(([k, v]) => <div key={k} className="line">{titles[k] ?? k}<b>{typeof v === 'boolean' ? (v ? 'да' : 'нет') : String(v)}</b></div>)}</>
}

/** Author, source, the current and the submitted revision and the journal of revisions. */
function Summary({record}: {record: Staff}) {
  const title = (k: string) => record.fields.find(f => f.id === k)?.title ?? k
  return <>
    <small>Автор: {record.author ?? 'неизвестен'} · Источник: {record.source_title} · {when(record.created_at)}{record.customer_new ? ' · новый клиент' : ''}</small>
    <div className={record.needs_resubmission ? 'status warn' : 'status'}>{intakeStatus(record)}</div>
    <FactList facts={record.facts} fields={record.fields}/>
    {record.comment && <div className="line">Комментарий<b>{record.comment}</b></div>}
    <details><summary>Поданная редакция {record.submitted_revision}</summary><FactList facts={record.submitted_facts} fields={record.fields}/></details>
    <details><summary>Редакции · {record.entries.length}</summary>{record.entries.map(e =>
      <p key={e.kind + e.revision}><small>{when(e.created_at)} · {e.author ?? '—'}</small> {KINDS[e.kind]} · редакция {e.revision}
        {e.changed?.length ? ' · изменено: ' + e.changed.map(title).join(', ') : ''}{e.reason ? ' · ' + e.reason : ''}</p>)}</details>
  </>
}

type AmendProps = {record: Staff, save: (values: FormValues, comment: string, reason: string) => void, cancel: () => void}

/** The correction form: it starts from the current revision; Escape cancels it. */
function AmendForm({record, save, cancel}: AmendProps) {
  const [values, setValues] = useState<FormValues>(() => formFromFacts(record.fields, record.facts))
  const [comment, setComment] = useState(record.comment)
  const [reason, setReason] = useState('')
  const form = useRef<HTMLFormElement>(null)
  useEffect(() => { focusSoon(() => form.current?.querySelector<HTMLElement>('input, select, textarea')) }, [])
  return <form ref={form} className="stack-tight" aria-label="Исправление данных обращения"
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); cancel() } }}
    onSubmit={e => { e.preventDefault(); save(values, comment.trim(), reason.trim()) }}>
    <IntakeFields fields={record.fields} values={values} set={setValues}/>
    <label>Комментарий сотрудника<textarea maxLength={500} value={comment} onChange={e => setComment(e.target.value)}/></label>
    <label>Причина исправления<input required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
    <div className="row"><button className="primary" disabled={!reason.trim()}>Сохранить исправление</button>
      <button type="button" onClick={cancel}>Отменить</button></div></form>
}

/** E01: the staff snapshot of a case created by an employee: author, source, revisions and the submitted one. */
export function IntakeRecord({caseId, run, fetch, note}: Props) {
  const [record, setRecord] = useState<Staff | null>(null)
  const [editing, setEditing] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  const last = useRef<{body: string, id: string} | null>(null)
  async function load() {
    const r = await api<Record_>(root + '/part1/intake/' + caseId)
    setRecord(r.staff ? r : null)
  }
  useEffect(() => { fetch(load) }, [caseId])
  if (!record) return null

  function stop() { setEditing(false); focusSoon(() => opener.current) }
  async function send(body: object, done: string) {
    const key = JSON.stringify(body)
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try { await api(root + '/part1/intake/' + caseId, {...body, event_id: last.current.id}) } catch (e) {
      // Someone else changed it: close the form, so a second click cannot send the old values over theirs.
      if (e instanceof ApiError && e.code === 'stale_intake') { last.current = null; stop(); await load() }
      throw e
    }
    last.current = null; note(done); stop(); await load()
  }
  // The fields are checked inside the command, so a wrong value is reported like any other refusal.
  const amend = (values: FormValues, comment: string, reason: string) => run(async () => {
    const {facts, error} = factsFromForm(record.fields, values)
    if (error) throw Error(error)
    await send({action: 'amend', expected: record.revision, facts, comment, reason},
      'Данные исправлены. Если изменились значимые поля, подайте обращение заново.')
  })
  return <section className="confirm" aria-label="Создано сотрудником">
    <b>Создано сотрудником</b>
    <Summary record={record}/>
    {!editing && <div className="row"><button type="button" ref={opener} onClick={() => setEditing(true)}>Исправить данные</button>
      {record.needs_resubmission && <button type="button" className="primary"
        onClick={() => run(() => send({action: 'submit', expected: record.revision}, 'Обращение подано заново.'))}>Подать заново</button>}</div>}
    {editing && <AmendForm record={record} save={amend} cancel={stop}/>}
  </section>
}
