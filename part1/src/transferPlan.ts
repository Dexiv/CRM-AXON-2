import {t as uiText} from './i18n/locale'
import {explain} from './api'
import type {Conversation, TransferResult} from './api'

/** One conversation of a transfer request: the owner and epoch the sender saw, and its idempotency key. */
export type Item = {chat_id: string, expected_owner: string, expected_epoch: number, event_id: string}

export function plan(conversations: Conversation[], newKey: () => string): Item[] {
  return conversations.filter(c => c.mode === 'human' && c.owner)
    .map(c => ({chat_id: c.chat_id, expected_owner: c.owner!, expected_epoch: c.owner_epoch, event_id: newKey()}))
}

/** Only the refused conversations, under their original keys; a stale one with the owner the server reported. */
export function retryItems(items: Item[], results: TransferResult[]): Item[] {
  const failed = new Map(results.filter(r => !r.ok).map(r => [r.chat_id, r]))
  return items.filter(i => failed.has(i.chat_id)).map(i => {
    const r = failed.get(i.chat_id)!
    return r.error === 'stale_owner' && r.owner && typeof r.owner_epoch === 'number'
      ? {...i, expected_owner: r.owner, expected_epoch: r.owner_epoch} : i
  })
}

export function merge(previous: TransferResult[], next: TransferResult[]): TransferResult[] {
  const fresh = new Map(next.map(r => [r.chat_id, r]))
  const known = new Set(previous.map(r => r.chat_id))
  return [...previous.map(r => fresh.get(r.chat_id) ?? r), ...next.filter(r => !known.has(r.chat_id))]
}

export const failedCount = (results: TransferResult[]) => results.filter(r => !r.ok).length

export function resultLine(r: TransferResult): string {
  if (r.ok) return (r.duplicate ? uiText("Уже передан ранее: ") : uiText("Передан: ")) + (r.owner_name ?? '')
  const reason = explain[r.error ?? ''] ?? r.error ?? uiText("неизвестная ошибка")
  return uiText("Не передан: ") + reason + (r.error === 'stale_owner' && r.owner_name ? uiText(" Сейчас у: ") + r.owner_name : '')
}
