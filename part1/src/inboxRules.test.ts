import {describe, it, expect} from 'vitest'
import {authorTitle, bubbleKind, channelLabel, composerState, deliveryText, filtersFor, isUnread, markSeen, matches, mergeList,
  mergeMessages, modeBadge, pollAfter, readSeen, replyProblem, requestReason, seenKey, stickToBottom, timeLabel, writeSeen} from './inboxRules'
import type {InboxItem, ThreadMessage, ThreadState} from './inboxRules'

const item = (over: Partial<InboxItem> = {}): InboxItem => ({chat_id: 'c1', channel: 'telegram', display_name: 'Гость Telegram …1222',
  mode: 'auto', interpreting: false, owner: null, owner_name: null, epoch: 0, closed_at: null, created_at: '2026-12-26T09:00:00Z',
  openable: true, preview: 'Здравствуйте', last_author: 'assistant', last_at: '2026-12-26T10:00:00Z', cases: [], ...over})
const message = (seq: number, over: Partial<ThreadMessage> = {}): ThreadMessage => ({seq, author: 'client', body: 'т' + seq,
  created_at: '2026-12-26T10:00:00Z', case_number: 1, author_name: null, greeting: false, delivery: null, ...over})

describe('channelLabel', () => {
  it('names Telegram and the web chat and renders an unknown provider generically', () => {
    expect(channelLabel('telegram')).toEqual({icon: '✈', title: 'Telegram'})
    expect(channelLabel('web')).toEqual({icon: '💬', title: 'Веб-чат'})
    expect(channelLabel('staff').title).toBe('Обращение сотрудника')
    expect(channelLabel('viber')).toEqual({icon: '🔗', title: 'Канал viber'})
  })
})

describe('modeBadge', () => {
  it('tells who leads the dialogue, the closed state first', () => {
    expect(modeBadge(item())).toBe('Ведёт ассистент')
    expect(modeBadge(item({mode: 'waiting'}))).toBe('Ждёт сотрудника')
    expect(modeBadge(item({mode: 'human', owner: 'm1', owner_name: 'demo'}), 'm1')).toBe('Ведёте вы')
    expect(modeBadge(item({mode: 'human', owner: 'm2', owner_name: 'employee'}), 'm1')).toBe('Ведёт employee')
    expect(modeBadge(item({mode: 'human', owner: 'm2'}), 'm1')).toBe('Ведёт сотрудник')
    expect(modeBadge(item({closed_at: '2026-12-26T11:00:00Z'}))).toBe('Закрыт')
  })
})

describe('bubbles', () => {
  it('puts the guest left, the assistant and staff right, system events in the middle', () => {
    expect(bubbleKind(message(1))).toBe('guest')
    expect(bubbleKind(message(2, {author: 'assistant'}))).toBe('assistant')
    expect(bubbleKind(message(3, {author: 'employee'}))).toBe('staff')
    expect(bubbleKind(message(4, {author: 'system'}))).toBe('system')
  })
  it('labels the assistant as AI and staff by name', () => {
    expect(authorTitle(message(1))).toBe('Гость')
    expect(authorTitle(message(2, {author: 'assistant'}))).toBe('ИИ-ассистент')
    expect(authorTitle(message(2, {author: 'assistant', greeting: true}))).toBe('ИИ-ассистент · приветствие')
    expect(authorTitle(message(3, {author: 'employee', author_name: 'demo'}))).toBe('demo')
    expect(authorTitle(message(3, {author: 'employee'}))).toBe('Сотрудник')
  })
})

describe('deliveryText', () => {
  it('shows the state of a channel message and points failures to the reconciliation', () => {
    expect(deliveryText(null)).toBeNull()
    expect(deliveryText('sent')).toEqual({text: 'отправлено', problem: false})
    expect(deliveryText('queued')).toEqual({text: 'в очереди', problem: false})
    expect(deliveryText('sending')).toEqual({text: 'отправляется', problem: false})
    expect(deliveryText('failed')).toEqual({text: 'ошибка отправки', problem: true})
    expect(deliveryText('unknown')).toEqual({text: 'результат неизвестен', problem: true})
    expect(deliveryText('cancelled')?.problem).toBe(false)
    expect(deliveryText('strange')).toEqual({text: 'неизвестно', problem: true})
  })
})

describe('timeLabel', () => {
  const now = new Date(2026, 11, 26, 15, 0)
  it('shows the time today, «вчера», the day this year and the full date before', () => {
    expect(timeLabel(new Date(2026, 11, 26, 9, 5).toISOString(), now)).toBe('09:05')
    expect(timeLabel(new Date(2026, 11, 25, 23, 59).toISOString(), now)).toBe('вчера')
    expect(timeLabel(new Date(2026, 1, 3, 8, 0).toISOString(), now)).toBe('03.02')
    expect(timeLabel(new Date(2025, 11, 31, 8, 0).toISOString(), now)).toBe('31.12.2025')
    expect(timeLabel('not a date', now)).toBe('')
    expect(timeLabel(null, now)).toBe('')
  })
})

describe('mergeMessages and pollAfter', () => {
  it('adds new messages in order without duplicates and takes the newer copy of a known one', () => {
    const merged = mergeMessages([message(1), message(2, {author: 'employee', delivery: 'queued'})],
      [message(3), message(2, {author: 'employee', delivery: 'sent'})])
    expect(merged.map(m => m.seq)).toEqual([1, 2, 3])
    expect(merged[1].delivery).toBe('sent')
  })
  it('prepends older history', () => {
    expect(mergeMessages([message(5), message(6)], [message(3), message(4)]).map(m => m.seq)).toEqual([3, 4, 5, 6])
  })
  it('reads again from the first message whose delivery is still pending, else after the last one', () => {
    expect(pollAfter([])).toBe(0)
    expect(pollAfter([message(1), message(2)])).toBe(2)
    expect(pollAfter([message(1), message(4, {author: 'employee', delivery: 'queued'}), message(5, {delivery: 'sending'})])).toBe(3)
    expect(pollAfter([message(1), message(4, {author: 'employee', delivery: 'sent'})])).toBe(4)
  })
  it('stops waiting for a pending delivery that is far back, so new messages still fit in one page', () => {
    const long = [message(1, {author: 'employee', delivery: 'queued'}), ...Array.from({length: 60}, (_, i) => message(i + 2))]
    expect(pollAfter(long)).toBe(61)
  })
})

describe('mergeList', () => {
  const at = (minute: number) => new Date(Date.UTC(2026, 11, 26, 10, minute)).toISOString()
  it('takes the fresh page as the whole list when nothing follows it', () => {
    const fresh = [item({chat_id: 'b', last_at: at(5)})]
    expect(mergeList([item({chat_id: 'a', last_at: at(1)})], fresh, null)).toEqual({items: fresh, next: null})
  })
  it('keeps the loaded older pages beyond the fresh page and their cursor', () => {
    const current = [item({chat_id: 'a', last_at: at(9)}), item({chat_id: 'b', last_at: at(8)}), item({chat_id: 'c', last_at: at(1)})]
    const fresh = [item({chat_id: 'b', last_at: at(10), preview: 'новое'}), item({chat_id: 'a', last_at: at(9)})]
    const merged = mergeList(current, fresh, 'cursor-2', 'cursor-old')
    expect(merged.items.map(i => i.chat_id)).toEqual(['b', 'a', 'c'])
    expect(merged.items[0].preview).toBe('новое')
    expect(merged.next).toBe('cursor-old')
  })
  it('drops a loaded conversation that left the filter inside the fresh page range', () => {
    const current = [item({chat_id: 'a', last_at: at(9)}), item({chat_id: 'gone', last_at: at(8)})]
    const merged = mergeList(current, [item({chat_id: 'a', last_at: at(9)}), item({chat_id: 'z', last_at: at(7)})], 'next', null)
    expect(merged.items.map(i => i.chat_id)).toEqual(['a', 'z'])
    expect(merged.next).toBe('next')
  })
})

describe('unread marker (client only)', () => {
  const storage = () => {
    const data = new Map<string, string>()
    return {getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => { data.set(k, v) }}
  }
  it('is scoped to the organization and the member', () => {
    expect(seenKey('nomad-lab', 'm1')).not.toBe(seenKey('nomad-lab', 'm2'))
    expect(seenKey('nomad-lab', 'm1')).not.toBe(seenKey('steppe-hostel', 'm1'))
  })
  it('marks a conversation unread until its last message has been seen', () => {
    const seen = markSeen({}, 'c1', '2026-12-26T10:00:00Z')
    expect(isUnread(item(), {})).toBe(true)
    expect(isUnread(item(), seen)).toBe(false)
    expect(isUnread(item({last_at: '2026-12-26T10:00:05Z'}), seen)).toBe(true)
    expect(isUnread(item({openable: false}), {})).toBe(false)
  })
  it('never moves the seen time back and does not mutate the map', () => {
    const first = markSeen({}, 'c1', '2026-12-26T10:00:00Z')
    expect(markSeen(first, 'c1', '2026-12-26T09:00:00Z')).toBe(first)
    const second = markSeen(first, 'c1', '2026-12-26T11:00:00Z')
    expect(first.c1).toBe('2026-12-26T10:00:00Z')
    expect(second.c1).toBe('2026-12-26T11:00:00Z')
  })
  it('survives broken storage and keeps a bounded number of entries', () => {
    const s = storage()
    s.setItem('k', '{broken')
    expect(readSeen(s, 'k')).toEqual({})
    s.setItem('k', '["array"]')
    expect(readSeen(s, 'k')).toEqual({})
    const many = Object.fromEntries(Array.from({length: 600}, (_, i) => ['c' + i, new Date(Date.UTC(2026, 0, 1, 0, i)).toISOString()]))
    writeSeen(s, 'k', many)
    const kept = readSeen(s, 'k')
    expect(Object.keys(kept)).toHaveLength(500)
    expect(kept.c599).toBeDefined()
    expect(kept.c0).toBeUndefined()
  })
})

describe('matches', () => {
  it('filters the loaded list by name, preview, channel and case number', () => {
    const row = item({cases: [{id: 'k', case_number: 3, stage: 'intake', request: false}]})
    expect(matches(row, '')).toBe(true)
    expect(matches(row, '1222')).toBe(true)
    expect(matches(row, 'здравств')).toBe(true)
    expect(matches(row, 'telegram')).toBe(true)
    expect(matches(row, '№3')).toBe(true)
    expect(matches(row, 'веб')).toBe(false)
  })
})

describe('filtersFor', () => {
  it('hides the assistant tab from employees, who never see assistant-led dialogues', () => {
    expect(filtersFor('admin').map(f => f[0])).toEqual(['all', 'assistant', 'waiting', 'mine'])
    expect(filtersFor('employee').map(f => f[0])).toEqual(['all', 'waiting', 'mine'])
  })
})

describe('composerState', () => {
  const thread = (over: Partial<ThreadState> = {}): ThreadState => ({mode: 'auto', owner: null, owner_name: null, closed_at: null,
    can_takeover: false, can_take: false, can_reply: false, ...over})
  it('offers exactly one action for the state of the dialogue', () => {
    expect(composerState(thread({can_takeover: true}))).toEqual({kind: 'takeover'})
    expect(composerState(thread({mode: 'waiting', can_take: true}))).toEqual({kind: 'take'})
    expect(composerState(thread({mode: 'human', can_reply: true}))).toEqual({kind: 'reply'})
  })
  it('explains why there is no action', () => {
    expect(composerState(thread({closed_at: 'x'}))).toEqual({kind: 'none', why: 'Разговор закрыт: отвечать в нём нельзя.'})
    const auto = composerState(thread())
    expect(auto.kind === 'none' && auto.why).toContain('ассистент')
    expect(composerState(thread({mode: 'human', owner_name: 'employee'}))).toEqual({kind: 'none', why: 'Диалог ведёт employee: отвечает он.'})
  })
})

describe('replyProblem', () => {
  it('requires text within the channel limit', () => {
    expect(replyProblem('   ', 4096)).toBe('Введите текст ответа.')
    expect(replyProblem('x'.repeat(4097), 4096)).toBe('Не длиннее 4096 символов: сейчас 4097.')
    expect(replyProblem(' привет ', 4096)).toBeNull()
  })
})

describe('requestReason', () => {
  it('explains in Russian why a request cannot be made now', () => {
    for (const code of ['assistant_leads', 'already_staff_intake', 'not_channel_dialogue', 'thread_closed'])
      expect(requestReason(code)).toMatch(/[а-я]/i)
    expect(requestReason(null)).toBeNull()
    expect(requestReason('other')).toBe('Оформить заявку сейчас нельзя (other).')
  })
})

describe('stickToBottom', () => {
  it('follows new messages only when the reader is at the bottom', () => {
    expect(stickToBottom({scrollTop: 600, scrollHeight: 1000, clientHeight: 400})).toBe(true)
    expect(stickToBottom({scrollTop: 570, scrollHeight: 1000, clientHeight: 400})).toBe(true)
    expect(stickToBottom({scrollTop: 100, scrollHeight: 1000, clientHeight: 400})).toBe(false)
  })
})
