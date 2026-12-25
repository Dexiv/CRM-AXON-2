import type {Row} from './api'

export type ContactSource = 'case' | 'customer' | null
export type CustomerChat = {chat_id: string, mode: string, profile: string, version: number, created_at: string, closed_at: string | null, owner?: string}
export type CustomerCase = {case_id: string, case_number: number, stage: string, deal_stage: string | null, deal_review: boolean,
  assignee: string | null, updated_at: string, chat_id: string, chat_url: string}
export type Customer = {id: string, name: string, contacts: {contact?: string}, chats: CustomerChat[], cases: CustomerCase[], next_offset: number | null}

const LABELS: Record<'case' | 'customer', string> = {case: 'Контакт из заявки', customer: 'Общий контакт клиента'}

/** The server says where a contact came from: an accepted request of this case, or the customer's shared record. */
export function contactLine(contacts?: {contact?: string}, source?: ContactSource) {
  const value = contacts?.contact
  if (!source || !value) return null
  return {label: LABELS[source], value}
}

/** A v1 guest contact typed before any accepted request: shown as unconfirmed, never as the request contact.
 *  The server sends the fields only to the owner or an administrator; the mask here is presentation only. */
export function unconfirmedContact(fields: Record<string, unknown>, source: ContactSource | undefined, schema: 1 | 2 | undefined, mayRead: boolean) {
  const value = fields.contact
  if (schema === 2 || source === 'case' || typeof value !== 'string' || !value.trim()) return null
  return {label: 'Неподтверждённый контакт', value: mayRead ? value : 'скрыто'}
}

/** A customer card case as a queue row, so it opens through the same card and the same checks. */
export function caseRow(item: CustomerCase, chats: CustomerChat[], customer: string) {
  const chat = chats.find(c => c.chat_id === item.chat_id)
  if (!chat) return null
  return {id: item.case_id, chat_id: item.chat_id, case_number: item.case_number, customer, version: chat.version,
    mode: chat.mode, assignee: item.assignee, deal_stage: item.deal_stage, deal_review: item.deal_review,
    closed_at: chat.closed_at, stage_title: null, next: '', cases_in_chat: 1} satisfies Row & Record<string, unknown>
}
