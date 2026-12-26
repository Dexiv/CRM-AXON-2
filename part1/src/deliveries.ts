import {t as uiText} from './i18n/locale'
/** D06: delivery reconciliation rules of AXON (axon/channels/deliveries.py) as the page needs them. */

export type DeliveryState = 'queued' | 'sending' | 'unknown' | 'sent' | 'failed' | 'cancelled'
export type Delivery = {id: string, chat_id: string, thread_id: string, seq: number | null, author: string, case_number: number | null,
  state: DeliveryState, external_id: string | null, updated_at: string, review?: {outcome: string, basis: string, evidence_id: string} | null}
export type QueueSnapshot = {digest: string, employee_ids: string[], automatic_count: number}
export type Outcome = 'sent' | 'failed'
export type Business = {case_number: number, stage: string, revision: number, mode: string, deal: string}

export const STATE_NAMES: Record<DeliveryState, string> = {get queued(){return uiText("В очереди")}, get sending(){return uiText("Отправляется")}, get unknown(){return uiText("Результат неизвестен")},
  get sent(){return uiText("Доставлено")}, get failed(){return uiText("Не доставлено")}, get cancelled(){return uiText("Снято с отправки")}}
export const OUTCOMES: Record<Outcome, {title: string, basis: string, evidence: string}> = {
  sent: {get title(){return uiText("Доставлено")}, basis: 'provider_receipt', get evidence(){return uiText("квитанция провайдера")}},
  failed: {get title(){return uiText("Не доставлено")}, basis: 'provider_rejection', get evidence(){return uiText("отказ провайдера")}}}

/** Only a send stuck in sending can be marked unknown; only an unknown one is reconciled by a person. */
export const deliveryActions = (state: DeliveryState) => ({markUnknown: state === 'sending', reconcile: state === 'unknown'})

/** The reconcile request: the basis follows the outcome, every queued employee reply is cancelled explicitly. */
export function reconcileBody(outcome: Outcome, queue: QueueSnapshot, provider: string, ids: {event: string, evidence: string}, external = '') {
  const body: Record<string, unknown> = {event_id: ids.event, outcome, basis: OUTCOMES[outcome].basis, evidence_id: ids.evidence,
    queue_digest: queue.digest, cancel_employee: queue.employee_ids}
  if (outcome === 'failed') return {body}
  const key = external.trim()
  const valid = provider === 'telegram' ? /^[1-9][0-9]{0,18}$/.test(key) : /^[A-Za-z0-9_.:=+/-]{1,256}$/.test(key) && !key.includes('://')
  if (!valid) return {error: provider === 'telegram' ? uiText("Номер сообщения Telegram: от 1 до 19 цифр.") : uiText("Номер квитанции: латинские буквы, цифры и знаки _.:=+/- без ссылки.")}
  return {body: {...body, external_id: key}}
}

/** Reconciliation records only the fact of delivery: the case and the deal must read the same before and after. */
export const sameBusiness = (a: Business, b: Business) =>
  a.case_number === b.case_number && a.stage === b.stage && a.revision === b.revision && a.mode === b.mode && a.deal === b.deal
