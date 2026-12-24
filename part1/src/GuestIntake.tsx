import {useState} from 'react'
import {api, ApiError, root} from './api'
import {formValues, mergeEdits, patchOf, shownSpecs, titlesOf} from './intake'
import type {IntakeState, Spec} from './intake'
import type {Run, Tab} from './shared'

type Started = {id: string, case_id: string, token: string, fields: Spec[]}
const MODES: Record<string, string> = {waiting: 'Диалог передан и ждёт сотрудника.', human: 'Диалог ведёт сотрудник.'}

/** One field of the profile, by its declared type. */
function FieldInput({spec: s, value, change}: {spec: Spec, value: string, change: (text: string) => void}) {
  const common = {'aria-label': s.title, value, onChange: (e: {target: {value: string}}) => change(e.target.value)}
  if (s.type === 'choice' || s.type === 'boolean') return <select {...common}><option value="">—</option>
    {(s.type === 'boolean' ? [['true', 'да'], ['false', 'нет']] : (s.values ?? []).map(v => [v, v])).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
  return <input {...common} type={s.type === 'date' ? 'date' : s.type === 'number' ? 'number' : 'text'} min={s.min} max={s.max} maxLength={s.max_length}/>
}

/** C01 for a universal schema v2 profile: the guest fills fields with update, sees what is missing and submits
 *  with the current revision. AXON computes no price for such a profile, so the page shows none. */
export function GuestIntake({code, title, run, go}: {code: string, title: string, run: Run, go: (tab: Tab) => void}) {
  const [chat, setChat] = useState<Started>()
  const [state, setState] = useState<IntakeState>()
  const [values, setValues] = useState<Record<string, string>>({})
  const read = (c: Started) => api<IntakeState>(root + '/chats/' + c.id, undefined, c.token)
  async function refresh(c: Started, keep?: IntakeState) {
    const next = await read(c)
    setState(next); setValues(typed => keep ? mergeEdits(keep.fields, typed, next.fields) : formValues(next.fields))
    return next
  }
  async function start() {
    const c = await api<Started>(root + '/chats', {profile: code})
    setChat(c); await refresh(c)
  }
  /** Every command carries the revision the guest saw; a stale one re-reads the form instead of guessing. */
  async function send(command: object) {
    if (!chat || !state) return
    try {
      await api(root + '/chats/' + chat.id, {...command, case_id: chat.case_id, event_id: crypto.randomUUID()}, chat.token)
    } catch (e) {
      // Any refusal may mean the dialogue moved on (a takeover, another tab): show the server state, keep unsaved typing.
      if (e instanceof ApiError) await refresh(chat, state).catch(() => undefined)
      if (e instanceof ApiError && e.code === 'stale_revision') throw Error(e.message + ' Форма обновлена с сервера — проверьте данные и повторите.')
      throw e
    }
    await refresh(chat)
  }
  async function save() {
    if (!state) return
    const result = patchOf(shownSpecs(chat!.fields, state), values, state.fields)
    if ('error' in result) throw Error(result.error)
    if (!Object.keys(result.patch).length) throw Error('Изменений нет. Заполните недостающие поля.')
    await send({action: 'update', fields: result.patch, revision: state.revision})
  }
  const input = (s: Spec) => <FieldInput spec={s} value={values[s.id] ?? ''} change={text => setValues(v => ({...v, [s.id]: text}))}/>
  if (!chat || !state) return <><h1>Путь гостя · {title}</h1>
    <p>Профиль универсальной схемы v2: гость заполняет поля заявки и отправляет её. Расчёта цены в этом профиле нет.</p>
    <button className="primary" onClick={() => run(start)}>Начать обращение</button></>
  const auto = state.mode === 'auto'
  const submitted = state.stage === 'submitted'
  const pending = patchOf(shownSpecs(chat.fields, state), values, state.fields)
  const dirty = 'error' in pending || Object.keys(pending.patch).length > 0
  return <><h1>Путь гостя · {title}</h1>
    <form className="panel" aria-label="Заявка гостя" onSubmit={e => { e.preventDefault(); run(save) }}>
      <div className="spread"><h2>Заявка · v{state.version}</h2><small>Ревизия {state.revision}</small></div>
      {shownSpecs(chat.fields, state).map(s => <label key={s.id}>{s.title}{input(s)}</label>)}
      {auto && !submitted && <>
        <p role="note">{state.missing.length ? 'Не заполнено: ' + titlesOf(chat.fields, state.missing).join(', ') + '.' : 'Все данные заполнены. Проверьте их и отправьте заявку.'}</p>
        <div className="row"><button className="primary">Сохранить данные</button>
          <button type="button" disabled={!state.allowed.includes('submit') || dirty}
            onClick={() => run(() => send({action: 'submit', revision: state.revision}))}>Отправить заявку</button></div>
        {dirty && state.allowed.includes('submit') && <small>Сначала сохраните изменения: отправляется то, что записано на сервере.</small>}</>}
      {submitted && <p><b>Заявка зарегистрирована</b> · подача {state.submission?.slice(0, 8)}. Это регистрация обращения, не оплата и не бронь.</p>}
      {auto && <button type="button" onClick={() => run(() => send({action: 'handoff'}))}>Позвать сотрудника</button>}
      {!auto && <><b>{MODES[state.mode] ?? state.mode}</b><p>Изменения и отправка от гостя закрыты сервером, пока диалог у сотрудника.</p>
        <button type="button" className="primary" onClick={() => go('cases')}>Открыть очередь</button></>}
      <button type="button" onClick={() => run(async () => { await refresh(chat) })}>Проверить состояние</button>
    </form></>
}
