import {t as uiText} from './i18n/locale'
import {useEffect, useRef, useState} from 'react'
import {api, ApiError, root} from './api'
import type {CaseService as Service} from './api'
import {dueLabel, fromLocalInput, noteLeft, NOTE_LIMIT, toLocalInput, when} from './serviceRecords'
import type {Run} from './shared'

type Props = {caseId: string, run: Run, fetch: Run, note: (s: string) => void, changed: () => Promise<void>}

/** E03: the team's due date and notes of a case. Separate service records: the guest never sees them,
 *  and they change neither the case, its deal nor its confirmation. */
export function CaseService({caseId, run, fetch, note, changed}: Props) {
  const [data, setData] = useState<Service>()
  const [due, setDue] = useState('')
  const [text, setText] = useState('')
  const key = useRef<{text: string, id: string} | null>(null)
  const url = root + '/part1/cases/' + caseId + '/service'

  function show(next: Service) { setData(next); setDue(toLocalInput(next.due)) }
  useEffect(() => { fetch(async () => show(await api<Service>(url))) }, [caseId])

  async function saveDue(value: string | null) {
    try {
      show(await api<Service>(url, {action: 'due', due: value, expected: data!.due_version}))
    } catch (e) {
      if (e instanceof ApiError && e.code === 'stale_due') { show(await api<Service>(url)) }
      throw e
    }
    note(value ? uiText("Срок сохранён.") : uiText("Срок снят."))
    await changed()
  }
  async function addNote() {
    const body = text.trim()
    // The same key for a resend of the same text: a lost answer cannot add the note twice.
    if (key.current?.text !== body) key.current = {text: body, id: crypto.randomUUID()}
    show(await api<Service>(url, {action: 'note', text: body, event_id: key.current.id}))
    key.current = null; setText(''); note(uiText("Заметка добавлена. Гость её не видит."))
  }

  if (!data) return null
  const left = noteLeft(text)
  const typed = fromLocalInput(due)
  return <section id="case-service" tabIndex={-1} className="confirm" aria-label={uiText("Срок и заметки команды")}>
    <b className={data.overdue ? 'overdue' : undefined}>{dueLabel(data.due, data.overdue)}</b>
    {data.due && data.due_by && <small>{uiText("Срок задал: ")}{data.due_by}</small>}
    <form className="row" onSubmit={e => { e.preventDefault(); if (typed) run(() => saveDue(typed)) }}>
      <label>{uiText("Срок заявки")}<input type="datetime-local" value={due} onChange={e => setDue(e.target.value)}/></label>
      <button disabled={!typed}>{uiText("Сохранить срок")}</button>
      {data.due && <button type="button" onClick={() => run(() => saveDue(null))}>{uiText("Снять срок")}</button>}
    </form>
    <small>{uiText("Закрытая, завершённая или отказная заявка не считается просроченной.")}</small>
    <form onSubmit={e => { e.preventDefault(); run(addNote) }}>
      <label>{uiText("Заметка для команды")}<textarea maxLength={NOTE_LIMIT + 20} value={text} onChange={e => setText(e.target.value)}
        aria-describedby="note-left"/></label>
      <div className="row"><small id="note-left">{left >= 0 ? `${uiText("Осталось символов: ")}${left}` : `${uiText("Слишком длинно на ")}${-left}`}</small>
        <button disabled={!text.trim() || left < 0}>{uiText("Добавить заметку")}</button></div>
    </form>
    <div aria-label={uiText("Заметки команды")}>
      {!data.notes.length && <small>{uiText("Заметок пока нет. Их видят только сотрудники, которым доступна заявка.")}</small>}
      {data.notes.map(n => <p key={n.id} className="note"><small>{n.author ?? uiText("система")} · {when(n.created_at)}</small><br/>{n.text}</p>)}
    </div>
  </section>
}
