import {describe, it, expect} from 'vitest'
import {channelOptions, filterInbox} from './inboxView'
import type {InboxItem} from './inboxRules'

const base: InboxItem = {chat_id: 'a', channel: 'web', display_name: 'Гость', mode: 'auto', interpreting: false,
  owner: null, owner_name: null, epoch: 1, closed_at: null, created_at: '2026-01-01T10:00:00Z', openable: true,
  preview: 'Трансфер', last_author: 'client', last_at: '2026-01-01T11:00:00Z', cases: []}

describe('loaded inbox filters', () => {
  it('retains sort order, intersects channel/search/unread and clears to the original list', () => {
    const read = {...base, chat_id: 'read'}, other = {...base, channel: 'telegram', chat_id: 'telegram'}
    const items = [other, read, base]
    expect(filterInbox(items, 'АНСФЕР', 'web', true, {read: base.last_at!})).toEqual([base])
    expect(filterInbox(items, '', '', false, {})).toEqual(items)
  })
  it('does not use a restricted preview for searching or treat a restricted item as unread', () => {
    const locked = {...base, openable: false}
    expect(filterInbox([locked], 'Трансфер', '', false, {})).toEqual([])
    expect(filterInbox([locked], '', '', true, {})).toEqual([])
  })
  it('keeps an active channel after polling and deduplicates options', () => {
    expect(channelOptions([base, {...base}], 'telegram').map(([id]) => id).sort()).toEqual(['telegram', 'web'])
    expect(channelOptions([], '')).toEqual([])
  })
})
