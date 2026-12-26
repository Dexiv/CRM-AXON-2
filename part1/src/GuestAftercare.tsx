import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
import {useState, useRef} from 'react'
import {api, root} from './api'
import type {Guest, Offer} from './api'
import type {Run} from './shared'

type Snapshot = {state: string, revision: number}
type Replacement = {case_id: string, offer?: Offer | null, reply?: string}
type Reply = {aftercare?: Snapshot, replacement?: Replacement}
type Props = {chat: Guest, offer: Offer, contact: string, checkIn: string | null, checkOut: string | null, canChange: boolean, run: Run}

const DECIDED: Record<string, string> = {get approved(){return uiText("Администратор одобрил запрос.")}, get rejected(){return uiText("Администратор отклонил запрос: заявка остаётся прежней.")},
  get withdrawn(){return uiText("Запрос отозван. Заявка остаётся прежней.")}}

/** The guest's commands on the submitted request. The server's record is read again after any failure, so a
 *  decision taken meanwhile (or a lost reply) never leaves the page with an old revision. */
function useAftercare(chat: Guest, offer: Offer) {
  const [snap, setSnap] = useState<Snapshot>({state: 'none', revision: 0})
  const [draft, setDraft] = useState<Replacement | null>(null)
  const [message, setMessage] = useState('')
  const last = useRef<{body: string, id: string} | null>(null)
  async function refresh() {
    const r = await api<{aftercare?: Snapshot}>(root + '/chats/' + chat.id + '?case_id=' + chat.case_id, undefined, chat.token)
    const now = r.aftercare ?? {state: 'none', revision: 0}
    setSnap(now)
    if (now.state !== 'draft') setDraft(null)
    return now
  }
  async function command(body: object, caseId = chat.case_id): Promise<Reply> {
    const key = JSON.stringify([body, caseId])
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try {
      const r = await api<Reply>(root + '/chats/' + chat.id, {...body, case_id: caseId, event_id: last.current.id}, chat.token)
      last.current = null
      return r
    } catch (e) {
      const now = await refresh().catch(() => null)
      if (now && DECIDED[now.state]) setMessage(DECIDED[now.state])
      throw e
    }
  }
  const base = () => ({offer_id: offer.id, expected_revision: snap.revision})
  return {snap, setSnap, draft, setDraft, message, setMessage, refresh, command, base}
}

function DateChange({checkIn, checkOut, send, run}: {checkIn: string, checkOut: string, send: (fields: object) => Promise<void>, run: Run}) {
  const [earlier, setEarlier] = useState(checkIn)
  const [later, setLater] = useState(checkOut)
  const change = () => run(async () => {
    if (!earlier || !later || earlier >= later) throw Error(uiText("Дата выезда должна быть позже даты заезда."))
    const fields = {...(earlier !== checkIn ? {check_in: earlier} : {}), ...(later !== checkOut ? {check_out: later} : {})}
    if (!Object.keys(fields).length) throw Error(uiText("Даты не изменились."))
    await send(fields)
  })
  return <div className="row"><label>{uiText("Новая дата заезда")}<input type="date" value={earlier} onChange={e => setEarlier(e.target.value)}/></label>
    <label>{uiText("Новая дата выезда")}<input type="date" value={later} onChange={e => setLater(e.target.value)}/></label>
    <button type="button" onClick={change}>{uiText("Изменить заявку")}</button></div>
}

/** AXON 0.77 requests after submission, for the web guest: cancel, change the dates, withdraw. The administrator decides. */
export function GuestAftercare({chat, offer, contact, checkIn, checkOut, canChange, run}: Props) {
  const a = useAftercare(chat, offer)
  const cancel = () => run(async () => {
    a.setSnap((await a.command({action: 'request_cancel', ...a.base()})).aftercare!); a.setMessage(uiText("Запрос на отмену отправлен. Решение примет администратор."))
  })
  const change = async (fields: object) => {
    const r = await a.command({action: 'request_change', ...a.base(), fields})
    a.setSnap(r.aftercare!); a.setDraft(r.replacement ?? null)
    a.setMessage(r.replacement?.offer ? uiText("Изменённая заявка рассчитана. Подтвердите её, чтобы отправить администратору.")
      : (r.replacement?.reply || uiText("Для новых дат предложения нет.")) + uiText(" Отзовите запрос, чтобы выбрать другие даты."))
  }
  const confirmDraft = () => run(async () => {
    if (!a.draft?.offer) return
    await a.command({action: 'accept', offer_id: a.draft.offer.id, fields: {contact: contact.trim()}}, a.draft.case_id)
    await a.refresh(); a.setMessage(uiText("Изменённая заявка отправлена и ждёт решения администратора."))
  })
  const withdraw = () => run(async () => {
    a.setSnap((await a.command({action: 'withdraw_request', ...a.base()})).aftercare!); a.setDraft(null); a.setMessage(DECIDED.withdrawn)
  })
  const check = () => run(async () => { const now = await a.refresh(); a.setMessage(DECIDED[now.state] ?? uiText("Решения пока нет.")) })
  const active = a.snap.state === 'pending' || a.snap.state === 'draft'
  return <section className="confirm" aria-label={uiText("Изменение заявки гостем")}>
    <b>{uiText("Изменить или отменить заявку")}</b>
    {a.message && <p role="status">{a.message}</p>}
    {a.draft?.offer && <div className="line">{uiText("Изменённая заявка")}<b>{Number(a.draft.offer.total).toLocaleString(uiFormatLocale())} {a.draft.offer.currency}</b></div>}
    {!active ? <>
      <div className="row"><button type="button" onClick={cancel}>{uiText("Отменить заявку")}</button></div>
      {canChange && checkIn !== null && checkOut !== null && <DateChange checkIn={checkIn} checkOut={checkOut} send={change} run={run}/>}
    </> : <div className="row">
      {a.draft?.offer && <button type="button" className="primary" onClick={confirmDraft}>{uiText("Подтвердить изменённую заявку")}</button>}
      <button type="button" onClick={withdraw}>{uiText("Отозвать запрос")}</button>
      <button type="button" onClick={check}>{uiText("Проверить решение")}</button></div>}
  </section>
}
