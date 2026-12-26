import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
/** AXON 0.77 requests after submission (aftercare): the words for each state; the server decides every step. */
export type Lifecycle = 'current' | 'cancel_pending' | 'change_pending' | 'cancelled' | 'replaced' | 'replacement_pending'
  | 'rejected' | 'withdrawn' | 'reconciling' | 'closed'
export type Snapshot = {state: string, revision: number, offer_id: string | null, kind?: 'cancel' | 'change',
  replacement_case_id?: string | null, case_id?: string}

/** For whoever opens the card, from the queue row (aftercare_state.disposition and the linked case numbers). */
export function lifecycleText(life: Lifecycle | null | undefined, replacedBy: number | null | undefined, replaces: number | null | undefined) {
  switch (life) {
    case 'cancel_pending': return uiText("Гость просит отменить заявку")
    case 'change_pending': return uiText("Гость просит изменить заявку") + (replacedBy ? uiText(": замена №") + replacedBy : '')
    case 'cancelled': return uiText("Отмена одобрена")
    case 'replaced': return uiText("Заменена заявкой") + (replacedBy ? ' №' + replacedBy : '')
    case 'replacement_pending': return uiText("Замена заявки") + (replaces ? ' №' + replaces : '') + uiText(" ждёт решения администратора")
    case 'rejected': return uiText("Изменение отклонено")
    case 'withdrawn': return uiText("Гость отозвал изменение")
    default: return replaces ? uiText("Замена заявки №") + replaces : null
  }
}

/** For the administrator, from the case's latest aftercare record. */
export function requestView(s: Snapshot) {
  const headline = s.state === 'draft' ? uiText("Гость готовит изменённую заявку и ещё не подтвердил её")
    : s.state === 'rejected' ? uiText("Запрос гостя отклонён")
    : s.state === 'withdrawn' ? uiText("Гость отозвал запрос")
    : null
  return {headline, decide: s.state === 'pending'}
}

/** The replacement case as the administrator's card reads it (GET chats/<chat>?case_id=<replacement>). */
export type ReplacementDetail = {case_number: number, fields: Record<string, unknown>,
  offer_history?: {id: string, total: string, currency: string}[], operations?: {kind: string, state: string, offer_id: string | null}[]}

const day = (v: unknown) => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) ? v.split('-').reverse().join('.') : null

/** What the guest asks for instead: the replacement's stay and the price of the offer they confirmed (else the newest). */
export function replacementSummary(d: ReplacementDetail) {
  const accepted = d.operations?.find(o => o.kind === 'request' && o.state === 'succeeded')?.offer_id
  const offers = d.offer_history ?? []
  const offer = offers.find(o => o.id === accepted) ?? offers[0]
  const start = day(d.fields.check_in), end = day(d.fields.check_out)
  return {title: uiText("Замена №") + d.case_number, dates: start && end ? uiText("заезд ") + start + uiText(", выезд ") + end : null,
    price: offer ? Number(offer.total).toLocaleString(uiFormatLocale()).replace(/\s/g, ' ') + ' ' + offer.currency : null}
}
