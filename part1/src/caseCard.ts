import {t as uiText} from './i18n/locale'
/** Pure rules of the case card (C02–C04): what to show, under which label, and what stays hidden. */

export type Message = {seq: number, body: string, author: string, created_at?: string}
export type Calculation = {unit: 'night' | 'package' | 'participant', quantity: number, amount: string, nights?: number,
  check_in?: string, check_out?: string, adults?: number, rooms?: number, children_ages?: string, category?: string,
  service?: string, kind?: string, session?: string}
export type OfferRecord = {id: string, total: string, currency: string, expires_at: string,
  evidence?: {item?: {label?: string, terms?: string, total?: string}, calculation?: Calculation, rate_id?: string, campaign?: string | null}}
export type Operation = {kind: string, state: string, id: string, offer_id?: string | null}
export type Change = {actor_id: string | null, created_at: string, payload: {action: string, from?: string | null, to?: string | null,
  mode?: string, revision?: number, scope?: string, handoff_reason?: string, related_cases?: string[], reason?: string, source?: string, changed?: string[]}}
export type Form = {schema: 1 | 2, fields: {id: string, title: string, type: string}[], private: string[]}
export type FieldLine = {key: string, label: string, value: string, private: boolean}

const COLLECTION: Record<string, string> = {get intake(){return uiText("Сбор данных")}, get offered(){return uiText("Предложение выдано")}, get requested(){return uiText("Заявка подана")},
  get review(){return uiText("Данные собраны, ждём подтверждения гостя")}, get submitted(){return uiText("Заявка отправлена гостем")}}

/** Collection state of the case itself, separate from the deal stage of the CRM funnel. */
export function collectionLabel(stage: string, form?: Form) {
  return COLLECTION[stage] ?? (form?.schema === 2 ? uiText("Сбор данных · шаг ") + stage : stage)
}

export function ownerLabel(owner: string | null | undefined, me: string) {
  if (!owner) return uiText("Не назначен")
  return owner === me ? uiText("Вы") : uiText("Другой сотрудник")
}

const AUTHORS: Record<string, string> = {get client(){return uiText("Гость")}, get assistant(){return uiText("Ассистент")}, get employee(){return uiText("Сотрудник")}, get system(){return uiText("Система")}}
export const authorLabel = (author: string) => AUTHORS[author] ?? author

/** Correspondence with the guest and service notes are shown apart, never in one list. */
export function splitMessages(messages: Message[]) {
  return {dialogue: messages.filter(m => m.author !== 'system'), notes: messages.filter(m => m.author === 'system')}
}

/** A value of a private field is shown only to the owner of the dialogue or an administrator.
 *  The contact is never taken from the raw fields: the server decides it through contacts and contact_source. */
export function visibleFields(fields: Record<string, unknown>, form: Form | undefined, names: Record<string, string>, mayReadPrivate: boolean): FieldLine[] {
  const titles = Object.fromEntries((form?.fields ?? []).map(f => [f.id, f.title]))
  const hidden = new Set(form?.private ?? ['contact'])
  // v1 decides the contact through accepted requests; a v2 profile may own a field named contact like any other.
  return Object.entries(fields).filter(([key]) => key !== 'contact' || form?.schema === 2).map(([key, raw]) => {
    const isPrivate = hidden.has(key) || key.startsWith('custom_')
    const value = isPrivate && !mayReadPrivate ? uiText("скрыто") : typeof raw === 'boolean' ? (raw ? uiText("да") : uiText("нет")) : String(raw)
    return {key, label: titles[key] ?? names[key] ?? key, value, private: isPrivate}
  })
}

export type Confirmation = {verified: boolean, reason: string | null, order: string[]}
type ConfirmInput = {mode: string, stage: string, verified: boolean, submission?: string | null,
  operations?: Operation[], available: {title: string}[], unavailable: {title: string, blocked_by?: string}[]}

/** Why a case has no submission confirmation and in which order the work may go on. */
export function confirmation(c: ConfirmInput): Confirmation {
  const verified = c.verified || !!c.submission
  if (verified) return {verified, reason: null, order: []}
  const unresolved = (c.operations ?? []).some(o => o.state === 'pending' || o.state === 'unknown')
  const closedToGuest = c.mode !== 'auto'
  const reason = unresolved ? uiText("Операция подачи не завершена: её результат не сверен.")
    : c.stage === 'requested' || c.stage === 'submitted' ? uiText("Данные заявки изменились после подачи: прежнее подтверждение к ним не относится.")
    : closedToGuest ? uiText("Гость не подтвердил заявку до передачи диалога. После передачи гость не может сам запросить расчёт или подтвердить заявку.")
    : uiText("Гость ещё не подтвердил заявку.")
  const needs = c.unavailable.filter(o => o.blocked_by === 'submission_required').map(o => o.title)
  const order = [
    unresolved ? uiText("Сначала сверьте результат операции подачи.") : closedToGuest ? uiText("Уточните данные у гостя ответом в переписке.") : uiText("Дождитесь подтверждения гостя или позовите его в диалог."),
    c.available.length ? uiText("Сейчас доступно: ") + c.available.map(o => o.title).join(', ') + '.' : uiText("Переходов, доступных без подтверждения, нет."),
  ]
  if (needs.length) order.push(uiText("Только после подтверждения гостя: ") + needs.join(', ') + '.')
  return {verified, reason, order}
}

const UNITS = {get night(){return uiText("ночь")}, get package(){return uiText("пакет")}, get participant(){return uiText("участник")}}

/** The calculation lines AXON stored with the offer, not a price recomputed by the page. */
export function offerLines(offer: OfferRecord) {
  const calc = offer.evidence?.calculation
  const item = offer.evidence?.item
  const lines: [string, string][] = []
  if (item?.label) lines.push([uiText("Тариф"), item.label + (offer.evidence?.rate_id ? ' (' + offer.evidence.rate_id + ')' : '')])
  if (calc) {
    lines.push([uiText("Основание цены"), UNITS[calc.unit] + ' × ' + calc.quantity + uiText(" по ") + calc.amount + ' ' + offer.currency])
    if (calc.check_in) lines.push([uiText("Даты"), calc.check_in + ' — ' + calc.check_out + uiText(" · ночей: ") + calc.nights])
    if (calc.unit === 'participant') lines.push([uiText("Услуга"), [calc.service, calc.kind, calc.session].filter(Boolean).join(' · ')])
  }
  if (offer.evidence?.campaign) lines.push([uiText("Правило продаж"), offer.evidence.campaign])
  lines.push([uiText("Итого"), offer.total + ' ' + offer.currency])
  if (item?.terms) lines.push([uiText("Условия"), item.terms])
  return lines
}

export const expired = (offer: {expires_at: string}, now: number) => now > Date.parse(offer.expires_at)

const ACTIONS: Record<string, string> = {get quote(){return uiText("Расчёт")}, get accept(){return uiText("Подтверждение гостя")}, get handoff(){return uiText("Передача сотруднику")}, get take(){return uiText("Сотрудник принял диалог")},
  get reply(){return uiText("Ответ сотрудника")}, get update(){return uiText("Гость уточнил данные")}, get submit(){return uiText("Гость отправил заявку")}, get message(){return uiText("Сообщение гостя")}, get new_case(){return uiText("Новая заявка")},
  get open_channel_case(){return uiText("Новая заявка из канала")}, get recover_owner(){return uiText("Администратор забрал диалог")}, get transfer(){return uiText("Диалог передан коллеге")}, get close(){return uiText("Разговор закрыт")}, get grant(){return uiText("Право гостя")},
  get staff_intake(){return uiText("Обращение создано сотрудником")}, get staff_amend(){return uiText("Сотрудник исправил данные обращения")}, get staff_submit(){return uiText("Сотрудник подал обращение заново")}}
const SOURCE_NAMES: Record<string, string> = {get phone(){return uiText("телефон")}, get visit(){return uiText("визит")}, get channel(){return uiText("канал")}}

/** One line of the case's action history. Conversation-wide entries never carry another case's content. */
export function changeLine(change: Change, stageName: (id: string) => string) {
  const p = change.payload
  const what = ACTIONS[p.action] ?? p.action
  if (p.scope === 'conversation') return what + uiText(" · для всего разговора")
  const move = p.from && p.to && p.from !== p.to ? ' · ' + stageName(p.from) + ' → ' + stageName(p.to) : ''
  const related = p.related_cases?.length ? uiText(" · затронуто других заявок разговора: ") + p.related_cases.length : ''
  const source = p.source ? uiText(" · источник: ") + (SOURCE_NAMES[p.source] ?? p.source) : ''
  const changed = p.changed?.length ? uiText(" · изменено полей: ") + p.changed.length : ''
  return what + move + source + changed + (p.revision !== undefined ? uiText(" · ревизия ") + p.revision : '') + related
}
