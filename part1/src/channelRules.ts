import {t as uiText} from './i18n/locale'
export type ChannelInfo = {id: string, provider: string, account: string, profile: string, enabled: boolean, review_topics: boolean,
  guest_choices: boolean, collect_seconds: number, callback: string, verification_configured: boolean, token_configured: boolean, revision?: string}
/** Old servers may be readable, but a write must never silently omit the CAS guard. */
export const validRevision = (v: unknown): v is string => typeof v === 'string' && /^[0-9a-f]{64}$/.test(v)
export const sameChannel = (a: ChannelInfo,b: ChannelInfo) => a.id===b.id&&a.profile===b.profile&&a.provider===b.provider&&a.account===b.account
export type InputEvent = {id: string, body: string, kind: string, created_at: string, state: string}
export type ReviewGroup = {input: InputEvent, thread_id: string, chat_id: string, mode: string, owner: string | null,
  expected_seq: number, expected_queue: string, pending_count: number, pending: InputEvent[]}
export type Review = {groups: ReviewGroup[], next_offset: number | null}

/** The callback is computed by the server from the organization and the channel; the page only adds its own origin. */
export const callbackUrl = (origin: string, path: string) => origin.replace(/\/$/, '') + path

/** The message collection window: whole seconds 0–5, as the server and the database constraint allow. */
export function windowSeconds(text: string) {
  if (!/^[0-5]$/.test(text.trim())) return null
  return Number(text.trim())
}

/** What a review decision may do. A new case and a handoff exist only while the assistant leads the dialogue. */
export function reviewChoices(mode: string, cases: number) {
  const auto = mode === 'auto'
  return {route: cases > 0, open: auto, handoff: auto,
    why: auto ? null : uiText("Диалог уже ведёт сотрудник: можно только направить сообщение в существующую заявку.")}
}

/** AXON answers every failed check with a bare invalid_input, so the page can only list what enabling needs. */
export function enableRefusal(code: string, enabling: boolean, provider: string, secretConfigured: boolean) {
  if (code !== 'invalid_input' || !enabling) return null
  const lead = uiText("Канал не включён. Сервер не называет причину; ")
  if (!secretConfigured) return lead + uiText("вероятно, на сервере не задан секрет подписи.")
  if (provider === 'telegram') return lead + uiText("проверьте секрет Telegram: 16–256 латинских букв, цифр, _ или -.")
  return lead + uiText("проверьте секрет подписи (не короче 16 символов ASCII) и отдельный токен подтверждения адреса, отличный от секрета.")
}

/** Each conversation once, in queue order. */
export const uniqueChats = (groups: {chat_id: string}[]) => [...new Set(groups.map(g => g.chat_id))]

export type CaseRef = {case_id: string, case_number: number}
/** AXON lists the cases only when a conversation has several; with one case it answers with that case itself. */
export function chatCases(chat: {cases?: CaseRef[], case_id?: string, case_number?: number}): CaseRef[] {
  if (chat.cases) return chat.cases
  return chat.case_id && chat.case_number ? [{case_id: chat.case_id, case_number: chat.case_number}] : []
}
