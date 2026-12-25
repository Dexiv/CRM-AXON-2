import {useEffect, useRef, useState} from 'react'
import {api, root} from './api'
import {focusSoon} from './focus'
import {IntakeFields} from './IntakeFields'
import {factsFromForm, formFromFacts} from './staffIntakeRules'
import type {Facts, FormValues, IntakeField, IntakeRecord} from './staffIntakeRules'
import {guarded, useEventKey} from './dialogueHooks'
import type {Run} from './shared'

export type DialogueForm = {case_id: string, case_number: number, fields: IntakeField[], facts: Facts, staff_record: IntakeRecord,
  allowed: boolean, reason: string | null}
type Props = {form: DialogueForm, run: Run, done: (record: IntakeRecord) => void, close: () => void}

/** «Оформить заявку из диалога»: the facts the assistant collected, checked and corrected by the member (E01 on this case). */
export function DialogueRequest({form, run, done, close}: Props) {
  const [values, setValues] = useState<FormValues>(() => formFromFacts(form.fields, form.facts))
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const panel = useRef<HTMLFormElement>(null)
  const events = useEventKey()
  useEffect(() => { focusSoon(() => panel.current?.querySelector<HTMLElement>('input, select, textarea')) }, [])

  function submit() {
    const {facts, error: problem} = factsFromForm(form.fields, values)
    if (problem) { setError(problem); return }
    const body = {facts, comment: comment.trim()}
    guarded(run, setError)(async () => {
      const made = await api<IntakeRecord>(root + '/part1/intake/' + form.case_id + '/dialogue', {...body, event_id: events.key(body)})
      events.reset()
      done(made)
    })
  }
  // noValidate: the bounds are checked by factsFromForm, so the reason is shown in Russian next to the form.
  return <form ref={panel} className="confirm" noValidate aria-label={'Оформление заявки №' + form.case_number}
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}
    onSubmit={e => { e.preventDefault(); submit() }}>
    <b>Заявка №{form.case_number} из диалога</b>
    <small>Проверьте данные, собранные ассистентом, и исправьте их по переписке. Заявка запишется от вашего имени с источником «Канал»;
      это не подтверждение гостя. Escape — закрыть форму.</small>
    <IntakeFields fields={form.fields} values={values} set={setValues}/>
    <label>Комментарий сотрудника<textarea maxLength={500} value={comment} onChange={e => setComment(e.target.value)}/></label>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="row"><button className="primary">Оформить заявку №{form.case_number}</button>
      <button type="button" onClick={close}>Отмена</button></div>
  </form>
}
