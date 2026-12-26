/** Web chat of a website visitor (plan of the channels, 2.3): pure rules of the page. The page talks to the core's
 *  own guest API (POST chats with an opening key, `message`, `quote`, `accept`, `handoff` with X-Chat-Token,
 *  GET chats/<id>?case_id=&after=) and reads one public part 1 endpoint: the greeting (part1/web_chat.py). */
import type {Offer} from '../api'

export type ChatProfile = 'hotel' | 'sport'
export type ChatParams = {org: string, profile: ChatProfile}
export type GuestMessage = {seq: number, author: string, body: string, created_at: string}
/** What one poll of GET chats/<id> gives the guest (a subset of the core's answer). */
export type ChatView = {mode: string, stage: string, interpreting: boolean, closed_at: string | null, offer: Offer | null,
  fields: Record<string, unknown>, messages: GuestMessage[]}
export type Step = 'none' | 'calculate' | 'offer' | 'submitted' | 'human' | 'closed'
export type CardState = {start: string, end: string, count: string, category: string, children: string,
  service: string, kind: string, session: string}
export type FieldSpec = {id: string, values?: string[]}

const SLUG = /^[-a-zA-Z0-9_]{1,100}$/  // the core's SlugField: no '/', '.', '%' or spaces
const PROFILES: readonly ChatProfile[] = ['hotel', 'sport']
/** axon.core.limits.MESSAGE_CHARS and the profile's contact field (max_length 100). */
export const MESSAGE_LIMIT = 8000
export const CONTACT_LIMIT = 100
export const POLL_SECONDS = 2

/** `?org=<slug>&profile=hotel|sport` (hotel by default); anything else is refused: the page then shows no chat. */
export function parseParams(search: string): ChatParams | null {
  const query = new URLSearchParams(search)
  const orgs = query.getAll('org'), profiles = query.getAll('profile')
  if (orgs.length !== 1 || profiles.length > 1 || !SLUG.test(orgs[0])) return null
  const profile = profiles.length ? profiles[0] : 'hotel'
  return (PROFILES as readonly string[]).includes(profile) ? {org: orgs[0], profile: profile as ChatProfile} : null
}

/** The link from the staff UI to the organization's web chat page. */
export const staffChatUrl = (org:string,profile:ChatProfile='hotel')=>'/part1/chat.html?org='+encodeURIComponent(org)+'&profile='+encodeURIComponent(profile)

export type BubbleKind = 'guest' | 'assistant' | 'staff' | 'system'
const BUBBLES: Record<string, {kind: BubbleKind, label: string}> = {
  client: {kind: 'guest', label: 'Вы'}, assistant: {kind: 'assistant', label: 'ИИ-ассистент'}, employee: {kind: 'staff', label: 'Сотрудник'}}
/** The guest sees no employee names: the core's guest history carries none. */
export const bubbleOf = (m: GuestMessage): {kind: BubbleKind, label: string} => BUBBLES[m.author] ?? {kind: 'system', label: 'Уведомление'}

export function mergeGuestMessages(current: GuestMessage[], incoming: GuestMessage[]): GuestMessage[] {
  const bySeq = new Map(current.map(m => [m.seq, m]))
  for (const m of incoming) bySeq.set(m.seq, m)
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq)
}

export const lastSeq = (messages: GuestMessage[]) => messages.length ? messages[messages.length - 1].seq : 0

/** The visitor's text sent at history position `from` stays as a pending bubble until a poll brings its stored copy. */
export const pendingShown = (text: string | null, messages: GuestMessage[], from: number) =>
  text !== null && !messages.some(m => m.seq > from && m.author === 'client' && m.body === text.trim())

/** «Ассистент печатает…»: a message is on its way, or the server interprets one while the assistant leads. */
export const typingShown = (sending: boolean, view: ChatView | null) =>
  sending || (!!view && view.interpreting && view.mode === 'auto')

/** The consent card follows the server: a request is made only by the guest's own quote and accept. */
export function consentStep(view: ChatView | null): Step {
  if (!view) return 'none'
  if (view.closed_at) return 'closed'
  if (view.stage === 'requested' || view.stage === 'submitted') return 'submitted'
  if (view.mode !== 'auto') return 'human'
  return view.offer ? 'offer' : 'calculate'
}

const text = (v: unknown, fallback = '') => typeof v === 'string' || typeof v === 'number' ? String(v) : fallback

/** The card's values from what the assistant collected (the case's facts). */
export function cardFrom(code: ChatProfile, fields: Record<string, unknown>): CardState {
  const count = code === 'hotel' ? fields.adults : fields.participants
  return {start: text(fields.check_in), end: text(fields.check_out), count: text(count, code === 'hotel' ? '2' : '1'),
    category: text(fields.category, 'Twin'), children: text(fields.children_ages, 'none'),
    service: text(fields.service, 'yoga'), kind: text(fields.kind, 'class'), session: text(fields.session_id, 'slot-1')}
}

/** Choice values from the profile fields the core returns when a chat opens. */
export const choicesOf = (specs: FieldSpec[] | undefined): Record<string, string[]> =>
  Object.fromEntries((specs ?? []).filter(s => Array.isArray(s.values)).map(s => [s.id, s.values as string[]]))

function wholeIn(raw: string, low: number, high: number): number | null {
  const n = Number(raw.trim())
  return raw.trim() && Number.isInteger(n) && n >= low && n <= high ? n : null
}

/** The fields of a `quote`, as the guest form sends them (one room for the hotel), or a Russian reason. */
export function quoteFields(code: ChatProfile, c: CardState, choices: Record<string, string[]>):
    {fields: Record<string, string | number>} | {error: string} {
  if (code === 'hotel') {
    if (!c.start || !c.end) return {error: 'Укажите даты заезда и выезда.'}
    if (c.start >= c.end) return {error: 'Дата выезда должна быть позже даты заезда.'}
    const adults = wholeIn(c.count, 1, 12)
    if (adults === null) return {error: 'Взрослых: целое число от 1 до 12.'}
    if (choices.category && !choices.category.includes(c.category)) return {error: 'Выберите категорию из списка.'}
    const children = c.children.trim() || 'none'
    if (children.length > 23) return {error: 'Возраст детей: не длиннее 23 символов.'}
    return {fields: {category: c.category, adults, rooms: 1, children_ages: children, check_in: c.start, check_out: c.end}}
  }
  const participants = wholeIn(c.count, 1, 8)
  if (participants === null) return {error: 'Участников: целое число от 1 до 8.'}
  const session = c.session.trim()
  if (c.kind === 'class' && !session) return {error: 'Укажите код занятия.'}
  if (session.length > 64) return {error: 'Код занятия: не длиннее 64 символов.'}
  return {fields: {kind: c.kind, participants, service: c.service, ...(c.kind === 'class' ? {session_id: session} : {})}}
}

export function quoteOutcome(reply: {offer?: Offer, reason?: string}): {offer: Offer} | {error: string} {
  if (reply.offer) return {offer: reply.offer}
  if (reply.reason === 'package_dates') return {error: 'Условия пакета требуют проверки. Можно оставить даты и уточнить варианты в чате.'}
  if (reply.reason === 'sales_closed') return {error: 'Продажа этого варианта не подтверждена. Уточните варианты на те же даты.'}
  return {error: 'Предложение не найдено. Проверьте даты и число гостей или напишите вопрос в чат.'}
}

export function messageProblem(value: string): string | null {
  const t = value.trim()
  if (!t) return 'Напишите сообщение.'
  return t.length > MESSAGE_LIMIT ? `Сообщение не длиннее ${MESSAGE_LIMIT} символов.` : null
}

export function contactProblem(value: string): string | null {
  const t = value.trim()
  if (!t) return 'Укажите телефон или почту для связи.'
  return t.length > CONTACT_LIMIT ? `Контакт не длиннее ${CONTACT_LIMIT} символов.` : null
}

const GUEST_ERRORS: Record<string, string> = {
  denied: 'Доступ к этому чату закрыт или истёк. Новое сообщение откроет новый чат.',
  not_found: 'Чат недоступен. Проверьте ссылку на страницу чата.',
  automation_stopped: 'Диалог ведёт сотрудник: расчёт и подтверждение теперь оформляет он. Напишите ему в чат.',
  interpretation_pending: 'Ассистент ещё отвечает на прошлое сообщение. Подождите несколько секунд.',
  already_transferred: 'Диалог уже передан сотруднику: он ответит в этом чате.',
  thread_closed: 'Разговор закрыт. Обновите страницу, чтобы начать новый чат.',
  invalid_input: 'Проверьте введённые данные.'}
/** The staff explanations of api.ts speak of cards and queues: the visitor gets their own words where they differ. */
export const guestErrorText = (code: string, fallback: string) => GUEST_ERRORS[code] ?? fallback

/** A failure without a JSON answer (network, a proxy page such as nginx 429): api.ts speaks of the stand to staff. */
export function visitorText(e: unknown): string {
  if (e instanceof TypeError) return 'Нет связи с сервером. Проверьте интернет и повторите.'
  if (e instanceof Error && e.message.startsWith('Сервер не вернул данные')) return 'Сервер временно недоступен. Повторите через минуту.'
  return e instanceof Error ? e.message : 'Проверьте соединение и повторите.'
}

export const offerExpired = (offer: Offer, now: number) => now > Date.parse(offer.expires_at)

export const clock = (iso: string) => {
  const d = new Date(iso)
  return isNaN(d.getTime()) ? '' : d.toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'})
}
