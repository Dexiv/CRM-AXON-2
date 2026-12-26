import {t as uiText} from './i18n/locale'
import {useState, useRef, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Run} from './shared'
import {bookingActions, bookingLabel} from './booking'
import type {Booking, OpAction} from './booking'
import {w} from './operations/workbench'

type Described = {case_id: string, case_revision: number, deal_revision: number, submitted: boolean, offer_id: string | null}
/** stamp: the card's revisions, so the panel reloads with the card; changed: reload the card after a decision. */
type Props = {caseId: string, admin: boolean, run: Run, fetch: Run, note: (s: string) => void, stamp: string, changed: () => Promise<void>,
  /** The guest's request after submission is open, or the request was cancelled or replaced (aftercare). */
  blocked: boolean,inactive?:boolean,interpreting?:boolean}
const REFERENCE = '[A-Za-z0-9][A-Za-z0-9_.\\-]{0,119}'
const REFERENCE_HINT = 'Латинские буквы, цифры и знаки _ . -, до 120 символов'

/** One review of a reserve without a result: mark it unknown after 15 minutes, or reconcile it with the supplier. */
function Review({op, reason, setReason, send}: {op: OpAction, reason: string, setReason: (s: string) => void,
  send: (body: object, done: string) => void}) {
  const [reference, setReference] = useState('')
  const resolve = (outcome: 'succeeded' | 'failed') => send({action: 'resolve', operation_id: op.id, outcome, reference: reference.trim()},
    outcome === 'succeeded' ? uiText("Бронь сверена: она есть у поставщика.") : uiText("Сверено: брони у поставщика нет."))
  const form = useRef<HTMLFormElement>(null)
  // The buttons are not submit buttons: check the fields here, so a wrong number is explained at its field.
  const checked = (act: () => void) => () => { if (form.current?.reportValidity()) act() }
  return <form ref={form} className="stack-tight" aria-label={uiText("Сверка резерва")} onSubmit={e => e.preventDefault()}>
    {op.action === 'resolve' && <label>{uiText("Номер у поставщика")}<input required pattern={REFERENCE} title={uiText(REFERENCE_HINT)} maxLength={120}
      value={reference} onChange={e => setReference(e.target.value)}/></label>}
    <label>{uiText("Основание решения")}<textarea required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
    {op.action === 'mark_unknown'
      ? <button type="button" disabled={!reason.trim()} onClick={checked(() => send({action: 'mark_unknown', operation_id: op.id}, uiText("Исход резерва отмечен неизвестным: нужна сверка с поставщиком.")))}>{uiText("Отметить исход неизвестным")}</button>
      : <div className="row"><button type="button" className="primary" disabled={!reason.trim() || !reference.trim()} onClick={checked(() => resolve('succeeded'))}>{uiText("Сверено: бронь есть")}</button>
        <button type="button" disabled={!reason.trim() || !reference.trim()} onClick={checked(() => resolve('failed'))}>{uiText("Сверено: брони нет")}</button></div>}
  </form>
}

/** AXON 0.77 booking of a case: its state for whoever opens the card; the decisions for the administrator only. */
export function BookingPanel({caseId, admin, run, fetch, note, stamp, changed, blocked,inactive,interpreting}: Props) {
  const [booking, setBooking] = useState<Booking | null>(null)
  const [info, setInfo] = useState<Described | null>(null)
  const [reference, setReference] = useState('')
  const [reason, setReason] = useState('')
  const last = useRef<{body: string, id: string} | null>(null)
  async function load() {
    setBooking(await api<Booking>(root + '/part1/cases/' + caseId + '/booking'))
    if (admin) setInfo(await api<Described>(root + '/cases/' + caseId + '/confirmation'))
  }
  useEffect(() => { fetch(load) }, [caseId, stamp])
  if (!booking) return null

  async function send(body: object, done: string) {
    if (!info) return
    const full = {...body, offer_id: info.offer_id, expected_case_revision: info.case_revision,
      expected_deal_revision: info.deal_revision, reason: reason.trim()}
    const key = JSON.stringify(full)
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try { await api(root + '/cases/' + caseId + '/confirmation', {...full, event_id: last.current.id}) } catch (e) {
      if (e instanceof ApiError && e.code === 'stale_revision') { last.current = null; await changed() }
      throw e
    }
    last.current = null; setReference(''); setReason(''); await changed(); note(done)
  }
  const acts=bookingActions(booking,{admin,submitted:!!info?.submitted,blocked:blocked||inactive||interpreting})
  const waiting = acts.open.some(o => o.action === null)
  return <section id="case-booking" tabIndex={-1} className="confirm" aria-label={uiText("Бронь")}>
    <b>{uiText("Бронь")}</b>
    <div className={booking.status === 'confirmed' ? 'status' : 'status warn'}>{bookingLabel(booking)}</div>
    {booking.reason && <small>{uiText("Причина: ")}{booking.reason}</small>}
    {acts.confirm && <form className="stack-tight" aria-label={uiText("Подтверждение брони")}
      onSubmit={e => { e.preventDefault(); run(() => send({action: 'confirm', reference: reference.trim()}, uiText("Бронь подтверждена и записана в журнал."))) }}>
      <small>{uiText("Подтвердите бронь, когда она оформлена у поставщика (например, в Exely). Ассистент поставщику не пишет.")}</small>
      <label>{uiText("Внешний номер брони")}<input required pattern={REFERENCE} title={uiText(REFERENCE_HINT)} maxLength={120} value={reference}
        onChange={e => setReference(e.target.value)}/></label>
      <label>{uiText("Основание подтверждения")}<textarea required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
      <button className="primary" disabled={!reference.trim() || !reason.trim()}>{uiText("Подтвердить бронь")}</button></form>}
    {(inactive||interpreting)&&admin&&booking.status==='none'&&<small>{w('cannotBook')}</small>}
    {blocked && admin && booking.status === 'none' && <small>{uiText("Пока гость меняет или отменяет заявку, а также после её отмены или замены, бронь по ней не подтверждается.")}</small>}
    {booking.status === 'failed' && admin && <small>{uiText("Резерв по этой заявке не удался. Новое подтверждение этой же заявки сервер не примет: оформите бронь заново через гостя или новую заявку.")}</small>}
    {interpreting&&acts.open.length>0&&<small>{w('pending')}</small>}
    {info && !interpreting && acts.open.filter(o => o.action).map(o => <Review key={o.id + o.state} op={o} reason={reason} setReason={setReason}
      send={(body, done) => run(() => send(body, done))}/>)}
    {waiting && <small>{uiText("Резерв ждёт ответа поставщика. Разобрать его можно через 15 минут после начала.")}</small>}
  </section>
}

type Queued = {id: string, case_id: string, state: string, review_required: boolean}
type QueuePage = {operations: Queued[], after: string | null}

/** Administrator: reserves without a result in the whole organization (axon.confirmations queue). */
export function UnresolvedBookings({fetch, stamp, openCase}: {fetch: Run, stamp: number,openCase?:(id:string)=>void}) {
  const [page, setPage] = useState<QueuePage>({operations: [], after: null})
  useEffect(() => { fetch(async () => setPage(await api<QueuePage>(root + '/confirmations'))) }, [stamp])
  const items = page.operations
  if (!items.length) return null
  return <section className="notifications" aria-label={uiText("Брони без результата")}>
    <b>{uiText("Брони без результата: ")}{items.length}{page.after ? '+' : ''}</b>
    <div className="row">{items.map(i=>openCase?<button type="button" key={i.id} onClick={()=>openCase(i.case_id)}>{w('openQueue')} {i.case_id.slice(0,8)}{i.review_required?' · '+w('resolve_booking'):''}</button>:<small key={i.id}>{i.case_id.slice(0,8)}</small>)}</div>
  </section>
}
