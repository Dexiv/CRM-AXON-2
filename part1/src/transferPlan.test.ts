import {describe, it, expect} from 'vitest'
import {plan, retryItems, merge, resultLine, failedCount} from './transferPlan'
import type {Conversation, TransferResult} from './api'

const owner = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
const other = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
const chat = (id: string, mode = 'human'): Conversation =>
  ({chat_id: id, mode, owner: mode === 'human' ? owner : null, owner_name: 'employee', owner_epoch: 2, cases: [{id: id + '-c1', case_number: 1}]})
let n = 0
const key = () => 'key-' + (++n)

describe('plan', () => {
  it('one item per conversation with the owner and epoch the administrator saw, each with its own key', () => {
    n = 0
    expect(plan([chat('c1'), chat('c2')], key)).toEqual([
      {chat_id: 'c1', expected_owner: owner, expected_epoch: 2, event_id: 'key-1'},
      {chat_id: 'c2', expected_owner: owner, expected_epoch: 2, event_id: 'key-2'}])
  })
  it('a conversation without an owner cannot be handed over', () => {
    expect(plan([chat('c1', 'waiting')], key)).toEqual([])
  })
})

describe('retryItems', () => {
  const items = [{chat_id: 'c1', expected_owner: owner, expected_epoch: 2, event_id: 'k1'},
    {chat_id: 'c2', expected_owner: owner, expected_epoch: 2, event_id: 'k2'}]
  it('resends only the refused conversations under their original keys', () => {
    const results: TransferResult[] = [{chat_id: 'c1', ok: true}, {chat_id: 'c2', ok: false, error: 'delivery_unresolved'}]
    expect(retryItems(items, results)).toEqual([items[1]])
  })
  it('after a stale refusal the retry carries the owner and epoch the server reported', () => {
    const results: TransferResult[] = [{chat_id: 'c1', ok: true}, {chat_id: 'c2', ok: false, error: 'stale_owner', owner: other, owner_epoch: 5}]
    expect(retryItems(items, results)).toEqual([{chat_id: 'c2', expected_owner: other, expected_epoch: 5, event_id: 'k2'}])
  })
  it('nothing to retry when all succeeded', () => {
    expect(retryItems(items, [{chat_id: 'c1', ok: true}, {chat_id: 'c2', ok: true}])).toEqual([])
  })
})

describe('merge and lines', () => {
  it('a retry result replaces the earlier result of the same conversation without touching the others', () => {
    const first: TransferResult[] = [{chat_id: 'c1', ok: true}, {chat_id: 'c2', ok: false, error: 'stale_owner'}]
    const merged = merge(first, [{chat_id: 'c2', ok: true}])
    expect(merged).toEqual([{chat_id: 'c1', ok: true}, {chat_id: 'c2', ok: true}])
    expect(first[1].ok).toBe(false)
    expect(failedCount(first)).toBe(1)
    expect(failedCount(merged)).toBe(0)
  })
  it('a line names the new owner or the Russian reason of the refusal', () => {
    expect(resultLine({chat_id: 'c1', ok: true, owner_name: 'employee_b'})).toBe('Передан: employee_b')
    expect(resultLine({chat_id: 'c1', ok: true, duplicate: true, owner_name: 'employee_b'})).toBe('Уже передан ранее: employee_b')
    expect(resultLine({chat_id: 'c1', ok: false, error: 'stale_owner', owner_name: 'demo'})).toBe('Не передан: Владелец диалога уже сменился. Обновите карточку. Сейчас у: demo')
    expect(resultLine({chat_id: 'c1', ok: false, error: 'not_found'})).toBe('Не передан: Объект больше недоступен.')
  })
})
