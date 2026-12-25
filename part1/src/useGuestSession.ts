import {useRef, useState} from 'react'
import {api, ApiError, root} from './api'
import type {Guest, Offer} from './api'
import {clearOpening, loadOpening, newOpeningKey, saveOpening} from './guestSession'

type Opened = Guest & {stage: string, mode: string, duplicate?: boolean}
type Detail = {offer?: Offer | null, fields?: Record<string, unknown>}
const stores = () => ({tab: sessionStorage, device: localStorage})
// A draft is restored once per page load for each organization and profile (a reload or a return), never on a tab
// switch inside the app. Opening a new chat counts too, so it cannot be followed by restoring an older draft.
const handled = new Set<string>()
// The server's answers that mean the stored key will never open this draft again: forget it. Anything else
// (network, quota, server error) keeps the key for the next load and is reported.
const GONE = new Set(['denied', 'not_found', 'event_collision'])

/** The guest page's AXON 0.77 web session: open with a fresh key, restore a draft after a reload, end the session. */
export function useGuestSession(code: string) {
  const [remember, setRemember] = useState(false)
  const key = useRef<string | null>(null)
  async function open(): Promise<Guest> {
    handled.add(root + ':' + code)
    const fresh = newOpeningKey()
    const chat = await api<Guest>(root + '/chats', {profile: code, opening_key: fresh, ...(remember ? {remember_draft: true} : {})})
    saveOpening(stores(), root, code, fresh, remember)  // only once the chat exists: a failed open keeps an older draft
    key.current = fresh
    return chat
  }
  /** The stored draft of this profile, if it is still a draft the assistant leads (before submission). */
  async function restore(): Promise<{chat: Opened, offer: Offer | null, fields: Record<string, unknown>} | null> {
    const name = root + ':' + code
    if (handled.has(name)) return null
    handled.add(name)
    const found = loadOpening(stores(), root, code)
    if (!found) return null
    try {
      const chat = await api<Opened>(root + '/chats', {profile: code, opening_key: found.key})
      if (!['intake', 'offered'].includes(chat.stage) || chat.mode !== 'auto') { clearOpening(stores(), root, code); return null }
      key.current = found.key; setRemember(found.remember)
      const detail = await api<Detail>(root + '/chats/' + chat.id + '?case_id=' + chat.case_id, undefined, chat.token)
      return {chat, offer: detail.offer ?? null, fields: detail.fields ?? {}}
    } catch (e) {
      if (e instanceof ApiError && GONE.has(e.code)) { clearOpening(stores(), root, code); return null }
      throw e
    }
  }
  /** After submission nothing is restored: the key leaves the storage, the page keeps it to end the session. */
  function forget() { clearOpening(stores(), root, code) }
  /** True when the server ended the session, false when access had already expired (the page starts anew either way). */
  async function end(chat: Guest): Promise<boolean> {
    let ended = true
    try {
      if (key.current) await api(root + '/chats/' + chat.id + '/draft-access', {action: 'end_session', opening_key: key.current}, chat.token)
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 'denied')) throw e
      ended = false
    }
    clearOpening(stores(), root, code); key.current = null
    return ended
  }
  return {remember, setRemember, open, restore, forget, end}
}
