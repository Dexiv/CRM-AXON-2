import {t as uiText} from './i18n/locale'
import {useEffect, useState} from 'react'
import {api, ApiError, root} from './api'
import type {Guest} from './api'
import {formValues, mergeEdits, patchOf, shownSpecs, titlesOf} from './intake'
import type {IntakeState, Spec} from './intake'
import type {Run, Tab} from './shared'
import {draftOfV2} from './guestSession'
import {useGuestSession} from './useGuestSession'

type Started = Guest & {fields: Spec[]}
const MODES: Record<string, string> = {get waiting(){return uiText("Диалог передан и ждёт сотрудника.")}, get human(){return uiText("Диалог ведёт сотрудник.")}}

/** One field of the profile, by its declared type. */
function FieldInput({spec: s, value, change}: {spec: Spec, value: string, change: (text: string) => void}) {
  const common = {'aria-label': s.title, value, onChange: (e: {target: {value: string}}) => change(e.target.value)}
  if (s.type === 'choice' || s.type === 'boolean') return <select {...common}><option value="">—</option>
    {(s.type === 'boolean' ? [['true', uiText("да")], ['false', uiText("нет")]] : (s.values ?? []).map(v => [v, v])).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
  return <input {...common} type={s.type === 'date' ? 'date' : s.type === 'number' ? 'number' : 'text'} min={s.min} max={s.max} maxLength={s.max_length}/>
}

/** C01 for a universal schema v2 profile: the guest fills fields with update, sees what is missing and submits
 *  with the current revision. AXON computes no price for such a profile, so the page shows none. */
export function GuestIntake({code, title, run, go}: {code: string, title: string, run: Run, go: (tab: Tab) => void}) {
  const [chat, setChat] = useState<Started>()
  const [state, setState] = useState<IntakeState>()
  const [values, setValues] = useState<Record<string, string>>({})
  const [info, setInfo] = useState('')
  // AXON 0.77 web session, as on the hotel and sport page: a draft before submission comes back after a reload.
  const session = useGuestSession(code, draftOfV2)
  const read = (c: Started) => api<IntakeState>(root + '/chats/' + c.id, undefined, c.token)
  async function refresh(c: Started, keep?: IntakeState) {
    const next = await read(c)
    setState(next); setValues(typed => keep ? mergeEdits(keep.fields, typed, next.fields) : formValues(next.fields))
    return next
  }
  useEffect(() => {
    run(async () => {
      const back = await session.restore()
      if (!back) return
      const c: Started = {...back.chat, fields: back.chat.fields as Spec[]}
      setChat(c); await refresh(c)
      setInfo(uiText("Черновик восстановлен: можно продолжить с того же шага."))
    })
  }, [code])
  async function start() {
    const opened = await session.open()
    const c: Started = {...opened, fields: opened.fields as Spec[]}
    setChat(c); setInfo(''); await refresh(c)
  }
  /** A submitted request is not a draft: nothing to restore after a reload (the page keeps the key to end the session). */
  async function submit() {
    if (!state) return
    await send({action: 'submit', revision: state.revision})
    session.forget()
  }
  /** AXON 0.77: the guest ends the web session; the old token is refused and «Начать обращение» opens a new chat. */
  async function endSession() {
    if (!chat) return
    if (state?.stage === 'submitted' && !confirm(uiText("Заявка не отменится, но вернуться к ней с этой страницы будет уже нельзя. Завершить сессию?"))) return
    const ended = await session.end(chat)
    setChat(undefined); setState(undefined); setValues({})
    setInfo(ended ? uiText("Сессия завершена. «Начать обращение» откроет новый чат.") : uiText("Доступ к прежнему чату уже истёк. «Начать обращение» откроет новый чат."))
  }
  /** Every command carries the revision the guest saw; a stale one re-reads the form instead of guessing. */
  async function send(command: object) {
    if (!chat || !state) return
    try {
      await api(root + '/chats/' + chat.id, {...command, case_id: chat.case_id, event_id: crypto.randomUUID()}, chat.token)
    } catch (e) {
      // Any refusal may mean the dialogue moved on (a takeover, another tab): show the server state, keep unsaved typing.
      if (e instanceof ApiError) await refresh(chat, state).catch(() => undefined)
      if (e instanceof ApiError && e.code === 'stale_revision') throw Error(e.message + uiText(" Форма обновлена с сервера — проверьте данные и повторите."))
      throw e
    }
    await refresh(chat)
  }
  async function save() {
    if (!state) return
    const result = patchOf(shownSpecs(chat!.fields, state), values, state.fields)
    if ('error' in result) throw Error(result.error)
    if (!Object.keys(result.patch).length) throw Error(uiText("Изменений нет. Заполните недостающие поля."))
    await send({action: 'update', fields: result.patch, revision: state.revision})
  }
  const input = (s: Spec) => <FieldInput spec={s} value={values[s.id] ?? ''} change={text => setValues(v => ({...v, [s.id]: text}))}/>
  if (!chat || !state) return <><h1>{uiText("Путь гостя · ")}{title}</h1>
    <p>{uiText("Профиль универсальной схемы v2: гость заполняет поля заявки и отправляет её. Расчёта цены в этом профиле нет. Черновик до отправки можно вернуть после перезагрузки страницы.")}</p>
    {info && <p role="status">{info}</p>}
    <label className="inline"><input type="checkbox" checked={session.remember} onChange={e => session.setRemember(e.target.checked)}/>{uiText("Запомнить черновик в этом браузере (до суток и до выхода из учётной записи)")}</label>
    <button className="primary" onClick={() => run(start)}>{uiText("Начать обращение")}</button></>
  const auto = state.mode === 'auto'
  const submitted = state.stage === 'submitted'
  const pending = patchOf(shownSpecs(chat.fields, state), values, state.fields)
  const dirty = 'error' in pending || Object.keys(pending.patch).length > 0
  return <><h1>{uiText("Путь гостя · ")}{title}</h1>
    {info && <p role="status">{info}</p>}
    <form className="panel" aria-label={uiText("Заявка гостя")} onSubmit={e => { e.preventDefault(); run(save) }}>
      <div className="spread"><h2>{uiText("Заявка · v")}{state.version}</h2><small>{uiText("Ревизия ")}{state.revision}</small></div>
      {shownSpecs(chat.fields, state).map(s => <label key={s.id}>{s.title}{input(s)}</label>)}
      {auto && !submitted && <>
        <p role="note">{state.missing.length ? uiText("Не заполнено: ") + titlesOf(chat.fields, state.missing).join(', ') + '.' : uiText("Все данные заполнены. Проверьте их и отправьте заявку.")}</p>
        <div className="row"><button className="primary">{uiText("Сохранить данные")}</button>
          <button type="button" disabled={!state.allowed.includes('submit') || dirty}
            onClick={() => run(submit)}>{uiText("Отправить заявку")}</button></div>
        {dirty && state.allowed.includes('submit') && <small>{uiText("Сначала сохраните изменения: отправляется то, что записано на сервере.")}</small>}</>}
      {submitted && <p><b>{uiText("Заявка зарегистрирована")}</b>{uiText(" · подача ")}{state.submission?.slice(0, 8)}{uiText(". Это регистрация обращения, не оплата и не бронь.")}</p>}
      {auto && <button type="button" onClick={() => run(() => send({action: 'handoff'}))}>{uiText("Позвать сотрудника")}</button>}
      {!auto && <><b>{MODES[state.mode] ?? state.mode}</b><p>{uiText("Изменения и отправка от гостя закрыты сервером, пока диалог у сотрудника.")}</p>
        <button type="button" className="primary" onClick={() => go('cases')}>{uiText("Открыть очередь")}</button></>}
      <button type="button" onClick={() => run(async () => { await refresh(chat) })}>{uiText("Проверить состояние")}</button>
    </form>
    {/* Outside the form: Enter in a field must not end the session. */}
    <div className="row"><button type="button" onClick={() => run(endSession)}>{uiText("Завершить и начать новый чат")}</button></div></>
}
