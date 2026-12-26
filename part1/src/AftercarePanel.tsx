import {t as uiText} from './i18n/locale'
import {useState, useRef, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Run} from './shared'
import {lifecycleText, replacementSummary, requestView} from './aftercareRules'
import type {Lifecycle, ReplacementDetail, Snapshot} from './aftercareRules'
import {w} from './operations/workbench'

type Row = {id: string, chat_id?: string, lifecycle?: Lifecycle | null, replaced_by?: number | null, replaces?: number | null}
type Props = {row: Row, admin: boolean, run: Run, fetch: Run, note: (s: string) => void, stamp: string,
  changed: () => Promise<void>, offerLost: (() => void) | null,inactive?:boolean,approveBlocked?:boolean}

/** AXON 0.77 request after submission: the state for whoever opens the card, the decision for the administrator. */
export function AftercarePanel({row, admin, run, fetch, note, stamp, changed, offerLost,inactive,approveBlocked}: Props) {
  const [snap, setSnap] = useState<Snapshot | null>(null)
  const [replacement, setReplacement] = useState<ReplacementDetail | null>(null)
  const [reason, setReason] = useState('')
  const last = useRef<{body: string, id: string} | null>(null)
  /** The request and, for a change, the replacement case through the card's own reading (the core's GET chats/<id>). */
  async function load() {
    const next = (await api<{aftercare: Snapshot}>(root + '/cases/' + row.id + '/aftercare')).aftercare
    setSnap(next)
    const other = next.replacement_case_id
    setReplacement(other && row.chat_id
      ? await api<ReplacementDetail>(root + '/chats/' + row.chat_id + '?case_id=' + encodeURIComponent(other)) : null)
  }
  useEffect(() => { if (admin) fetch(load) }, [row.id, stamp])
  const text = lifecycleText(row.lifecycle, row.replaced_by, row.replaces)
  const view = snap ? requestView(snap) : {headline: null, decide: false}
  if (!text && !view.headline && !view.decide) return null

  async function decide(action: 'approve' | 'reject') {
    if (!snap) return
    const body = {action, offer_id: snap.offer_id, expected_revision: snap.revision, reason: reason.trim()}
    const key = JSON.stringify(body)
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try { await api(root + '/cases/' + row.id + '/aftercare', {...body, event_id: last.current.id}) } catch (e) {
      if (e instanceof ApiError && e.code === 'stale_revision') { last.current = null; await load(); await changed() }
      throw e
    }
    last.current = null; setReason('')
    // A decision changes neither the chat nor the deal revision: reload this panel's own record too.
    await load(); await changed()
    note(action === 'approve' ? uiText("Запрос гостя одобрен и записан в журнал.") : uiText("Запрос гостя отклонён, гость увидит отказ."))
  }
  const cancelled = row.lifecycle === 'cancelled'
  return <section id="case-aftercare" tabIndex={-1} className="confirm" aria-label={uiText("Запрос гостя после подачи")}>
    <b>{uiText("Запрос гостя после подачи")}</b>
    {text && <div className={row.lifecycle === 'cancel_pending' || row.lifecycle === 'change_pending' ? 'status warn' : 'status'}>{text}</div>}
    {view.headline && <small>{view.headline}</small>}
    {admin && replacement && <Replacement detail={replacement}/>}
    {admin&&view.decide&&(inactive||approveBlocked)&&<small>{w('cannotDecide')}</small>}
    {admin && view.decide && !inactive && <form className="stack-tight" aria-label={uiText("Решение по запросу гостя")} onSubmit={e => e.preventDefault()}>
      <small>{uiText("Одобрение меняет только заявку в CRM. Бронь у поставщика меняйте отдельно.")}</small>
      <label>{uiText("Основание решения по запросу")}<textarea required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
      <div className="row"><button type="button" className="primary" disabled={!reason.trim()||!!approveBlocked} onClick={() => run(() => decide('approve'))}>{uiText("Одобрить")}</button>
        <button type="button" disabled={!reason.trim()} onClick={() => run(() => decide('reject'))}>{uiText("Отклонить")}</button></div></form>}
    {cancelled && offerLost && <div className="row"><small>{uiText("Сделка ещё открыта: сервер не закрывает её сам.")}</small>
      <button type="button" onClick={offerLost}>{uiText("Перевести в «Отказ»")}</button></div>}
  </section>
}

function Replacement({detail}: {detail: ReplacementDetail}) {
  const r = replacementSummary(detail)
  return <div className="line" role="group" aria-label={uiText("Изменённая заявка")}><div><b>{r.title}</b>
    <small>{[r.dates, r.price].filter(Boolean).join(' · ') || uiText("Даты и цена замены ещё не рассчитаны.")}</small></div></div>
}

type Queued = Snapshot & {case_id: string}

/** Administrator: requests after submission waiting for a decision in the whole organization (axon.aftercare queue). */
export function GuestRequests({fetch, stamp,openCase}: {fetch: Run, stamp: number,openCase?:(id:string)=>void}) {
  const [page, setPage] = useState<{requests: Queued[], after: string | null}>({requests: [], after: null})
  useEffect(() => { fetch(async () => setPage(await api(root + '/aftercare'))) }, [stamp])
  if (!page.requests.length) return null
  return <section className="notifications" aria-label={uiText("Запросы гостей после подачи")}>
    <b>{uiText("Запросы гостей после подачи: ")}{page.requests.length}{page.after ? '+' : ''}</b>
    <div className="row">{page.requests.map(r=>openCase?<button type="button" key={r.case_id} onClick={()=>openCase(r.case_id)}>{w('openQueue')} {r.case_id.slice(0,8)} · {r.kind==='change'?uiText("изменение"):uiText("отмена")}{r.state==='draft'?' · '+w('draft_change'):''}</button>:<small key={r.case_id}>{r.case_id.slice(0,8)}</small>)}</div>
  </section>
}
