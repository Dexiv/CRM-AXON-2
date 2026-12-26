import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
/** «Диалоги»: pure rules of the conversation list, the thread and the composer (API: part1/inbox.py). */
import type {Role} from './api'

export type CaseBrief = {id:string,case_number:number,stage:string|null,request:boolean|null,sale?:boolean}
export type InboxItem = {chat_id: string, profile?:string,owner_unavailable?:boolean,channel: string, display_name: string, mode: string, interpreting: boolean,
  owner: string | null, owner_name: string | null, epoch: number, closed_at: string | null, created_at: string,
  openable: boolean, preview: string | null, last_author: string | null, last_at: string | null, cases: CaseBrief[]}
export type InboxPage = {conversations: InboxItem[], next: string | null}
export type ThreadMessage = {seq: number, author: string, body: string, created_at: string, case_number: number,
  author_name: string | null, greeting: boolean, delivery: string | null}
export type ThreadState = {mode: string, owner: string | null, owner_name: string | null, closed_at: string | null,
  can_takeover: boolean, can_take: boolean, can_reply: boolean}
export type Thread = ThreadState & {chat_id: string, profile?:string,owner_unavailable?:boolean,channel: string, display_name: string, interpreting: boolean, epoch: number,
  created_at: string, cases: CaseBrief[], can_request: boolean, reply_limit: number, last_seq: number,
  more_before: boolean | null, messages: ThreadMessage[]}
export type Filter = 'all' | 'assistant' | 'waiting' | 'mine'

const CHANNELS: Record<string, {icon: string, title: string}> = {telegram: {icon: '✈', title: 'Telegram'},
  web: {icon: '💬', get title(){return uiText("Веб-чат")}}, staff: {icon: '📞', get title(){return uiText("Обращение сотрудника")}},
  whatsapp: {icon: '🟢', title: 'WhatsApp'}, instagram: {icon: '📷', title: 'Instagram'}}
/** Providers whose messages go out through a channel delivery (the others are read in the browser). */
export const MESSENGERS = new Set(['telegram', 'whatsapp', 'instagram'])

export const channelLabel = (kind: string) => CHANNELS[kind] ?? {icon: '🔗', title: uiText("Канал ") + kind}

export function modeBadge(c: {mode: string, owner: string | null, owner_name: string | null, closed_at: string | null}, me = ''): string {
  if (c.closed_at) return uiText("Закрыт")
  if (c.mode === 'auto') return uiText("Ведёт ассистент")
  if (c.mode === 'waiting') return uiText("Ждёт сотрудника")
  if (c.owner && c.owner === me) return uiText("Ведёте вы")
  return uiText("Ведёт ") + (c.owner_name ?? uiText("сотрудник"))
}

export type Bubble = 'guest' | 'assistant' | 'staff' | 'system'
const BUBBLES: Record<string, Bubble> = {client: 'guest', assistant: 'assistant', employee: 'staff', system: 'system'}
export const bubbleKind = (m: ThreadMessage): Bubble => BUBBLES[m.author] ?? 'system'

export function authorTitle(m: ThreadMessage): string {
  const kind = bubbleKind(m)
  if (kind === 'guest') return uiText("Гость")
  if (kind === 'assistant') return uiText("ИИ-ассистент") + (m.greeting ? uiText(" · приветствие") : '')
  if (kind === 'staff') return m.author_name ?? uiText("Сотрудник")
  return uiText("Система")
}

const DELIVERY: Record<string, {text: string, problem: boolean}> = {sent: {get text(){return uiText("отправлено")}, problem: false},
  queued: {get text(){return uiText("в очереди")}, problem: false}, sending: {get text(){return uiText("отправляется")}, problem: false},
  failed: {get text(){return uiText("ошибка отправки")}, problem: true}, unknown: {get text(){return uiText("результат неизвестен")}, problem: true},
  cancelled: {get text(){return uiText("снято с отправки")}, problem: false}}
/** The delivery of a message sent into a channel; null when the message is not delivered through one. */
export function deliveryText(state: string | null): {text: string, problem: boolean} | null {
  if (state === null) return null
  return DELIVERY[state] ?? {text: uiText("неизвестно"), problem: true}
}
export const DELIVERY_HINT = 'Проверьте и сверьте отправку во вкладке «Каналы», блок «Доставка сообщений».'

const pad = (n: number) => String(n).padStart(2, '0')
const dayStart = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()
/** A short list time: today the time, yesterday «вчера», this year the day, else the full date. */
export function timeLabel(iso: string | null, now = new Date()): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (isNaN(d.getTime())) return ''
  const days = Math.round((dayStart(now) - dayStart(d)) / 86400000)
  if (days === 0) return pad(d.getHours()) + ':' + pad(d.getMinutes())
  if (days === 1) return uiText("вчера")
  const day = pad(d.getDate()) + '.' + pad(d.getMonth() + 1)
  return d.getFullYear() === now.getFullYear() ? day : day + '.' + d.getFullYear()
}
export const fullTime = (iso: string | null) => iso ? new Date(iso).toLocaleString(uiFormatLocale(), {dateStyle: 'short', timeStyle: 'short'}) : ''

/** Known messages with the newer copies of re-read ones (delivery states change), in history order. */
export function mergeMessages(current: ThreadMessage[], incoming: ThreadMessage[]): ThreadMessage[] {
  const bySeq = new Map(current.map(m => [m.seq, m]))
  for (const m of incoming) bySeq.set(m.seq, m)
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq)
}

const PENDING = new Set(['queued', 'sending'])
/** How far back a pending delivery is read again: a page (100) always has room for new messages after it. */
export const PENDING_WINDOW = 50
/** The `after` cursor of the next poll: just before the first message still being delivered among the last
 *  PENDING_WINDOW ones, so its state is read again, else the last known message. */
export function pollAfter(messages: ThreadMessage[]): number {
  const recent = messages.slice(-PENDING_WINDOW)
  const pending = recent.find(m => m.delivery !== null && PENDING.has(m.delivery))
  if (pending) return pending.seq - 1
  return messages.length ? messages[messages.length - 1].seq : 0
}

const time = (iso: string | null) => iso ? Date.parse(iso) : 0
/** Keyset order of the API: newest activity first, then the id. */
const before = (a: InboxItem, b: InboxItem) => time(a.last_at) > time(b.last_at) || (time(a.last_at) === time(b.last_at) && a.chat_id < b.chat_id)

/** The fresh first page replaces what it covers; pages loaded with «Показать ещё» beyond it are kept with their cursor. */
export function mergeList(current: InboxItem[], fresh: InboxItem[], freshNext: string | null, currentNext: string | null = null) {
  if (!freshNext || !fresh.length) return {items: fresh, next: freshNext}
  const edge = fresh[fresh.length - 1]
  const seen = new Set(fresh.map(i => i.chat_id))
  const beyond = current.filter(i => !seen.has(i.chat_id) && before(edge, i))
  return beyond.length ? {items: [...fresh, ...beyond], next: currentNext} : {items: fresh, next: freshNext}
}

/** Client-only unread marker: the time of the last message seen per conversation, in localStorage per user. */
export type Seen = Record<string, string>
type Store = {getItem: (k: string) => string | null, setItem: (k: string, v: string) => void}
const SEEN_LIMIT = 500
export const seenKey = (org: string, member: string) => 'axon.part1.inbox.seen:' + org + ':' + member

export function readSeen(storage: Store, key: string): Seen {
  try {
    const value: unknown = JSON.parse(storage.getItem(key) ?? '{}')
    if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
    return Object.fromEntries(Object.entries(value).filter(([, v]) => typeof v === 'string')) as Seen
  } catch { return {} }
}

export function writeSeen(storage: Store, key: string, seen: Seen) {
  const kept = Object.entries(seen).sort((a, b) => Date.parse(b[1]) - Date.parse(a[1])).slice(0, SEEN_LIMIT)
  try { storage.setItem(key, JSON.stringify(Object.fromEntries(kept))) } catch { /* storage full or blocked: the marker stays in memory */ }
}

export function markSeen(seen: Seen, chat: string, iso: string | null): Seen {
  if (!iso || (seen[chat] && Date.parse(seen[chat]) >= Date.parse(iso))) return seen
  return {...seen, [chat]: iso}
}

export const isUnread = (c: InboxItem, seen: Seen) => c.openable && !!c.last_at && (!seen[c.chat_id] || Date.parse(c.last_at) > Date.parse(seen[c.chat_id]))

/** Search inside the loaded list only: name, preview, channel and case numbers. */
export function matches(c: InboxItem, query: string): boolean {
  const q = query.trim().toLowerCase().replace(/\s+/g, '')
  if (!q) return true
  const text = [c.display_name, c.profile??'', c.preview ?? '', channelLabel(c.channel).title, ...c.cases.map(k => '№' + k.case_number)].join(' ')
  return text.toLowerCase().replace(/\s+/g, '').includes(q)
}

const FILTERS: [Filter, string][] = [['all', 'Все'], ['assistant', 'Ведёт ассистент'], ['waiting', 'Ждут сотрудника'], ['mine', 'Мои']]
/** Employees never see assistant-led dialogues (decision 6), so their tab is not offered. */
export const filtersFor = (role: Role) => FILTERS.filter(([id]) => role === 'admin' || id !== 'assistant')

export type Composer = {kind: 'takeover' | 'take' | 'reply'} | {kind: 'none', why: string}
export function composerState(t: ThreadState): Composer {
  if (t.closed_at) return {kind: 'none', why: uiText("Разговор закрыт: отвечать в нём нельзя.")}
  if (t.can_takeover) return {kind: 'takeover'}
  if (t.can_take) return {kind: 'take'}
  if (t.can_reply) return {kind: 'reply'}
  if (t.mode === 'auto') return {kind: 'none', why: uiText("Диалог ведёт ИИ-ассистент. Перехватить его может администратор.")}
  return {kind: 'none', why: uiText("Диалог ведёт ") + (t.owner_name ?? uiText("другой сотрудник")) + uiText(": отвечает он.")}
}

export function replyProblem(text: string, limit: number): string | null {
  const value = text.trim()
  if (!value) return uiText("Введите текст ответа.")
  if (value.length > limit) return `${uiText("Не длиннее ")}${limit}${uiText(" символов: сейчас ")}${value.length}.`
  return null
}

const REASONS: Record<string, string> = {
  get assistant_leads(){return uiText("Диалог ведёт ассистент: сначала перехватите его или возьмите из очереди «Ждут сотрудника».")},
  get already_staff_intake(){return uiText("Заявка из этого диалога уже оформлена: исправляйте её данные в карточке заявки.")},
  get not_channel_dialogue(){return uiText("Оформить заявку из диалога можно только для диалога из мессенджера.")},
  get thread_closed(){return uiText("Разговор закрыт.")}}
export function requestReason(code: string | null): string | null {
  if (!code) return null
  return REASONS[code] ?? `${uiText("Оформить заявку сейчас нельзя (")}${code}).`
}

/** The reader is at the bottom (within a small margin): new messages scroll into view, else the position stays. */
export const stickToBottom = (el: {scrollTop: number, scrollHeight: number, clientHeight: number}) =>
  el.scrollHeight - el.scrollTop - el.clientHeight <= 40
