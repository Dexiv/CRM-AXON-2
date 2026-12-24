import {describe, it, expect} from 'vitest'
import {deliveryActions, reconcileBody, sameBusiness, STATE_NAMES} from './deliveries'
import {explain} from './api'

const queue = {digest: 'a'.repeat(64), employee_ids: ['e1'], automatic_count: 1}
const ids = {event: '11111111-1111-4111-8111-111111111111', evidence: '22222222-2222-4222-8222-222222222222'}

describe('deliveryActions', () => {
  it('marks only a sending delivery unknown and reconciles only an unknown one', () => {
    expect(deliveryActions('sending')).toEqual({markUnknown: true, reconcile: false})
    expect(deliveryActions('unknown')).toEqual({markUnknown: false, reconcile: true})
    for (const s of ['queued', 'sent', 'failed', 'cancelled'] as const) expect(deliveryActions(s)).toEqual({markUnknown: false, reconcile: false})
  })
  it('names every state in Russian', () => {
    expect(Object.values(STATE_NAMES).every(n => /[а-я]/i.test(n))).toBe(true)
  })
})

describe('reconcileBody', () => {
  it('a refusal by the provider needs no receipt and cancels the queued employee replies explicitly', () => {
    expect(reconcileBody('failed', queue, 'instagram', ids)).toEqual({body: {event_id: ids.event, outcome: 'failed', basis: 'provider_rejection',
      evidence_id: ids.evidence, queue_digest: queue.digest, cancel_employee: ['e1']}})
  })
  it('a delivered message carries the provider receipt number', () => {
    expect(reconcileBody('sent', queue, 'instagram', ids, ' mid.123 ')).toMatchObject({body: {basis: 'provider_receipt', external_id: 'mid.123'}})
  })
  it('refuses a receipt the server would refuse', () => {
    expect(reconcileBody('sent', queue, 'telegram', ids, 'abc')).toHaveProperty('error')
    expect(reconcileBody('sent', queue, 'instagram', ids, 'https://x')).toHaveProperty('error')
    expect(reconcileBody('sent', queue, 'instagram', ids, '')).toHaveProperty('error')
  })
})

describe('sameBusiness', () => {
  const b = {case_number: 1, stage: 'intake', revision: 0, mode: 'auto', deal: 'Новые'}
  it('compares the case and the deal, not the delivery', () => {
    expect(sameBusiness(b, {...b})).toBe(true)
    expect(sameBusiness(b, {...b, deal: 'В работе'})).toBe(false)
  })
})

describe('explanations', () => {
  it('every delivery refusal of the server has a Russian explanation', () => {
    for (const code of ['delivery_unresolved', 'delivery_not_stale', 'delivery_not_unknown', 'delivery_in_progress', 'receipt_conflict', 'queue_changed', 'input_pending'])
      expect(explain[code]).toMatch(/[а-я]/i)
  })
})
