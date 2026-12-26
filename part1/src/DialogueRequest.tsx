import {t as uiText} from './i18n/locale'
import {useLayoutEffect, useRef, useState} from 'react'
import {api, root} from './api'
import {focusSoon} from './focus'
import {IntakeFields} from './IntakeFields'
import {handoffLabel} from './HandoffContext'
import {factsFromForm, formFromFacts} from './staffIntakeRules'
import type {Facts, FormValues, IntakeField, IntakeRecord} from './staffIntakeRules'
import {guarded, useEventKey} from './dialogueHooks'
import type {Run} from './shared'

export type DialogueForm = {case_id: string, case_number: number, fields: IntakeField[], facts: Facts, staff_record: IntakeRecord,
  allowed: boolean, reason: string | null, origin?: "dialogue"|"web_dialogue"}
type Props = {form: DialogueForm, initialFacts?: Facts, run: Run, done: (record: IntakeRecord) => void, close: () => void}

/** «Оформить заявку из диалога»: the facts the assistant collected, checked and corrected by the member (E01 on this case). */
export function DialogueRequest({form, initialFacts, run, done, close}: Props) {
  const [values, setValues] = useState<FormValues>(() => formFromFacts(form.fields, initialFacts??form.facts))
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const panel = useRef<HTMLFormElement>(null)
  const events = useEventKey()
  useLayoutEffect(() => {
    const first = panel.current?.querySelector<HTMLElement>('input, select, textarea')
    if (!first) return
    // Keyboard reopen must finish focusing before the operator starts editing a
    // different field. A deferred unconditional focus can send their input to
    // the wrong control between focus/select and text insertion.
    first.focus()
    if (document.activeElement !== first) {
      focusSoon(() => document.activeElement === document.body ? first : null)
    }
  }, [])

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
  return <form ref={panel} className="confirm" noValidate aria-label={uiText("Оформление заявки №") + form.case_number}
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}
    onSubmit={e => { e.preventDefault(); submit() }}>
    <b>{uiText("Заявка №")}{form.case_number}{uiText(" из диалога")}</b>
    <small>{form.origin==="web_dialogue"?handoffLabel("webForm"):uiText("Проверьте данные, собранные ассистентом, и исправьте их по переписке. Заявка запишется от вашего имени с источником «Канал»; это не подтверждение гостя. Escape — закрыть форму.")}</small>
    <IntakeFields fields={form.fields} values={values} set={setValues}/>
    <label>{uiText("Комментарий сотрудника")}<textarea maxLength={500} value={comment} onChange={e => setComment(e.target.value)}/></label>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <div className="row"><button className="primary">{uiText("Оформить заявку №")}{form.case_number}</button>
      <button type="button" onClick={close}>{uiText("Отмена")}</button></div>
  </form>
}
