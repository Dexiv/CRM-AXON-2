import {t as uiText,useLocale} from './i18n/locale'
import {useState, useEffect, useRef} from 'react'
import {api, ApiError, root} from './api'
import {wc} from './workspace/copy'
import {modeName} from './shared'
import {collectionLabel} from './caseCard'
import {deliveryActions, OUTCOMES, reconcileBody, sameBusiness, STATE_NAMES} from './deliveries'
import type {Business, Delivery, Outcome, QueueSnapshot} from './deliveries'
import type {Run} from './shared'

type Opened = {row: Delivery, queue: QueueSnapshot, before: Business, ids: {event: string, evidence: string}}
type ChatView = {case_id?: string, case_number?: number, stage?: string, revision?: number, mode: string, cases?: {case_id: string, case_number: number}[]}
const FILTERS: [string, string][] = [['all', 'Все'], ['unknown', 'Результат неизвестен'], ['sending', 'Отправляются'], ['queued', 'В очереди']]

/** The case and its deal as the server reads them now: the business result next to which a delivery is reconciled. */
async function business(row: Delivery): Promise<Business> {
  let chat = await api<ChatView>(root + '/chats/' + row.chat_id)
  if (chat.cases) {
    const target = chat.cases.find(c => c.case_number === (row.case_number ?? 1)) ?? chat.cases[0]
    chat = await api<ChatView>(root + '/chats/' + row.chat_id + '?case_id=' + target.case_id)
  }
  const deal = await api<{enabled: boolean, title?: string, revision?: number}>(root + '/cases/' + chat.case_id + '/deal')
  return {case_number: chat.case_number!, stage: chat.stage!, revision: chat.revision!, mode: chat.mode,
    deal: deal.enabled ? deal.title + uiText(" (решение ") + deal.revision + ')' : uiText("без воронки")}
}
const describeBusiness = (b: Business) => uiText("заявка № ") + b.case_number + uiText(": сбор «") + collectionLabel(b.stage) + uiText("», ревизия ") + b.revision +
  uiText(", режим «") + (modeName[b.mode] ?? b.mode) + uiText("», этап сделки «") + b.deal + '»'

const AUTHORS: Record<string, string> = {get employee(){return uiText("ответ сотрудника")}, get assistant(){return uiText("ответ ассистента")}}
const STALE = new Set(['queue_changed', 'delivery_not_unknown', 'input_pending', 'delivery_in_progress'])

function DeliveryRow({row, run, markUnknown, start}: {row: Delivery, run: Run, markUnknown: (r: Delivery) => Promise<void>, start: (r: Delivery) => Promise<void>}) {
  const can = deliveryActions(row.state)
  return <div className="line">
    <div><b>{STATE_NAMES[row.state]}</b><small>{uiText("Заявка № ")}{row.case_number ?? '—'}{uiText(" · сообщение № ")}{row.seq ?? '—'} · {AUTHORS[row.author] ?? uiText("служебный вопрос")}</small>
      {row.review && <small>{uiText("Сверено: ")}{OUTCOMES[row.review.outcome as Outcome]?.title ?? row.review.outcome}{uiText(" · основание ")}{row.review.basis === 'provider_receipt' ? uiText("квитанция провайдера") : uiText("отказ провайдера")}</small>}</div>
    {can.markUnknown && <button onClick={() => run(() => markUnknown(row))}>{uiText("Пометить: результат неизвестен")}</button>}
    {can.reconcile && <button onClick={() => run(() => start(row))}>{uiText("Сверить доставку")}</button>}</div>
}

type FormProps = {opened: Opened, outcome: Outcome, setOutcome: (o: Outcome) => void, receipt: string, setReceipt: (s: string) => void,
  submit: () => void, close: () => void}
/** The reconcile dialog: focus moves into it, Escape and «Отмена» close it. */
function ReconcileForm({opened, outcome, setOutcome, receipt, setReceipt, submit, close}: FormProps) {
  const first = useRef<HTMLInputElement>(null)
  useEffect(() => {
    // The page is still busy (fieldset disabled) for a moment after the dialog opens: retry for a few frames.
    let frames = 0, id = 0
    const focus = () => { first.current?.focus(); if (document.activeElement !== first.current && ++frames < 30) id = requestAnimationFrame(focus) }
    id = requestAnimationFrame(focus)
    return () => cancelAnimationFrame(id)
  }, [opened])
  const queued = opened.queue.employee_ids.length + opened.queue.automatic_count
  return <form className="confirm" aria-label={uiText("Сверка доставки")} onSubmit={e => { e.preventDefault(); submit() }}
    onKeyDown={e => { if (e.key === 'Escape') close() }}>
    <b>{uiText("Сверка доставки · заявка № ")}{opened.row.case_number ?? '—'}</b>
    <small>{uiText("Сейчас: ")}{describeBusiness(opened.before)}{uiText(". Сверка это не изменит.")}</small>
    <fieldset className="row"><legend>{uiText("Что подтвердил провайдер")}</legend>
      {(Object.keys(OUTCOMES) as Outcome[]).map(o => <label key={o} className="inline row"><input ref={outcome === o ? first : undefined} type="radio" name="outcome"
        checked={outcome === o} onChange={() => setOutcome(o)}/>{OUTCOMES[o].title}{uiText(" · основание: ")}{OUTCOMES[o].evidence}</label>)}</fieldset>
    {outcome === 'sent' && <label>{uiText("Номер квитанции провайдера")}<input required value={receipt} onChange={e => setReceipt(e.target.value)}/></label>}
    <small>{uiText("Номер записи сверки: ")}{opened.ids.evidence.slice(0, 8)}. {queued
      ? uiText("Будут сняты с отправки ответы сотрудника (") + opened.queue.employee_ids.length + uiText(") и ассистента (") + opened.queue.automatic_count + ').'
      : uiText("Других сообщений в очереди отправки нет.")}</small>
    <div className="row"><button className="primary">{uiText("Подтвердить сверку")}</button><button type="button" onClick={close}>{uiText("Отмена")}</button></div></form>
}

/** D06: deliveries of one channel. Reconciliation records whether the guest got a message; it never changes the case. */
export function DeliveryPanel({channel, provider, run, fetch, note, changed}: {channel: string, provider: string, run: Run, fetch: Run, note: (s: string) => void, changed: () => Promise<void>}) {
  const locale=useLocale(),[filter, setFilter] = useState('all'),[loadState,setLoadState]=useState<'loading'|'ready'|'error'>('loading')
  const loadTurn=useRef(0)
  const [rows, setRows] = useState<Delivery[]>()
  const [opened, open] = useState<Opened>()
  const [outcome, setOutcome] = useState<Outcome>('failed')
  const [receipt, setReceipt] = useState('')
  const [result, setResult] = useState('')
  const base = root + '/channels/' + channel + '/deliveries'
  async function load(state=filter) {
    const ticket=++loadTurn.current;setRows(undefined);setLoadState('loading')
    try{const r=await api<{deliveries:Delivery[]}>(base+'?state='+state);if(!Array.isArray(r.deliveries))throw Error('invalid deliveries');if(ticket===loadTurn.current){setRows(r.deliveries);setLoadState('ready')}}
    catch(e){if(ticket===loadTurn.current){setLoadState('error');if(e instanceof ApiError&&e.code==='denied')throw e}}
  }
  useEffect(()=>{open(undefined);fetch(()=>load(filter));return()=>{loadTurn.current++}},[channel,filter])
  async function markUnknown(row: Delivery) {
    await api(base + '/' + row.id + '/mark-unknown', {event_id: crypto.randomUUID()})
    note(uiText("Отправка помечена как «результат неизвестен». Сверьте её по данным провайдера.")); await load()
  }
  async function start(row: Delivery) {
    const {queue} = await api<{queue: QueueSnapshot | null}>(base + '/' + row.id + '/reconcile')
    // The server sends no queue once the delivery is no longer unknown: it was reconciled elsewhere.
    if (!queue) { await load(); throw new ApiError('delivery_not_unknown') }
    open({row, queue, before: await business(row), ids: {event: crypto.randomUUID(), evidence: crypto.randomUUID()}})
    setOutcome('failed'); setReceipt(''); setResult('')
  }
  async function reconcile(o: Opened) {
    const request = reconcileBody(outcome, o.queue, provider, o.ids, receipt)
    if ('error' in request) throw Error(request.error)
    try {
      await api(base + '/' + o.row.id + '/reconcile', request.body)
    } catch (e) {
      if (e instanceof ApiError && STALE.has(e.code)) { open(undefined); await load(); throw Error(e.message + uiText(" Список обновлён — откройте сверку заново.")) }
      throw e
    }
    const after = await business(o.row)
    setResult(uiText("Доставка сверена: ") + OUTCOMES[outcome].title.toLowerCase() + '. ' + (sameBusiness(o.before, after)
      ? uiText("Бизнес-результат не изменился — ") + describeBusiness(after) + '.'
      : uiText("Заявка за это время изменилась другим действием: было ") + describeBusiness(o.before) + uiText(", стало ") + describeBusiness(after) + '.'))
    open(undefined); note(uiText("Доставка сверена.")); await load(); await changed()
  }
  return <section className="panel" aria-label={uiText("Доставка сообщений")}>
    <div className="spread"><h2>{uiText("Доставка сообщений")}</h2>
      <div className="row"><label>{uiText("Состояние")}<select aria-label={uiText("Состояние")} value={filter} onChange={e => setFilter(e.target.value)}>
        {FILTERS.map(([v, t]) => <option key={v} value={v}>{uiText(t)}</option>)}</select></label>
        <button onClick={() => run(() => load())}>{uiText("Обновить доставки")}</button></div></div>
    <small>{uiText("Пока результат отправки гостю не подтверждён, сервер не даёт открыть новую заявку, передать или закрыть разговор. Сверка фиксирует только факт доставки: этап заявки, предложение и подача не меняются. Показаны последние 100 отправок.")}</small>
    {loadState==='loading'&&<p role="status">{wc(locale,'deliveryLoad')}</p>}
    {loadState==='error'&&<p role="alert" className="ax-config-attention">{wc(locale,'deliveryError')}</p>}
    {loadState==='ready'&&rows&&!rows.length&&<p>{uiText("Отправок в этом состоянии нет.")}</p>}
    {rows?.map(row => <DeliveryRow key={row.id} row={row} run={run} markUnknown={markUnknown} start={start}/>)}
    {opened && <ReconcileForm opened={opened} outcome={outcome} setOutcome={setOutcome} receipt={receipt} setReceipt={setReceipt}
      submit={() => run(() => reconcile(opened))} close={() => open(undefined)}/>}
    {result && <p className="confirm">{result}</p>}
  </section>
}
