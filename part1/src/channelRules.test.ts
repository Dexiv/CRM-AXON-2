import {describe, it, expect} from 'vitest'
import {callbackUrl, reviewChoices, windowSeconds, enableRefusal, chatCases, uniqueChats, validRevision} from './channelRules'
import {explain} from './api'

describe('callbackUrl', () => {
  it('turns the server-computed callback path into the address to paste into the provider', () => {
    expect(callbackUrl('https://crm.example', '/hooks/nomad-lab/1b2c')).toBe('https://crm.example/hooks/nomad-lab/1b2c')
  })
})

describe('windowSeconds', () => {
  it('accepts whole seconds from 0 to 5', () => {
    expect(windowSeconds('0')).toBe(0)
    expect(windowSeconds('5')).toBe(5)
  })
  it('refuses anything else instead of sending it to the server', () => {
    for (const bad of ['6', '-1', '2.5', '', 'x']) expect(windowSeconds(bad)).toBeNull()
  })
})

describe('reviewChoices', () => {
  it('offers routing, a new case and a handoff while the assistant leads the dialogue', () => {
    expect(reviewChoices('auto', 1)).toEqual({route: true, open: true, handoff: true, why: null})
  })
  it('keeps only routing into an existing case once a person leads the dialogue', () => {
    const c = reviewChoices('human', 2)
    expect(c).toMatchObject({route: true, open: false, handoff: false})
    expect(c.why).toMatch(/сотрудник/)
  })
  it('cannot route when the conversation has no case to route into', () => {
    expect(reviewChoices('auto', 0).route).toBe(false)
  })
})

describe('channel refusals', () => {
  it('explains every refusal of the channel and review endpoints in words', () => {
    for (const code of ['account_unavailable', 'case_limit', 'queue_changed', 'stale_history',
      'input_not_awaiting_review', 'already_transferred', 'delivery_unresolved', 'channel_unavailable', 'input_pending', 'stale_cases'])
      expect(explain[code], code).toBeTruthy()
  })
})

describe('enableRefusal', () => {
  it('names the missing signature secret when none is configured', () => {
    expect(enableRefusal('invalid_input', true, 'instagram', false)).toMatch(/не задан секрет подписи/)
  })
  it('never mentions a confirmation token for Telegram, which has none', () => {
    const text = enableRefusal('invalid_input', true, 'telegram', true)!
    expect(text).toMatch(/Telegram/)
    expect(text).not.toMatch(/токен подтверждения/)
  })
  it('lists both possible causes for Instagram and WhatsApp once a secret exists, instead of guessing one', () => {
    const text = enableRefusal('invalid_input', true, 'whatsapp', true)!
    expect(text).toMatch(/секрет подписи/)
    expect(text).toMatch(/токен подтверждения/)
  })
  it('leaves other refusals and plain saves alone', () => {
    expect(enableRefusal('invalid_input', false, 'instagram', false)).toBeNull()
    expect(enableRefusal('denied', true, 'instagram', false)).toBeNull()
  })
})

describe('chatCases', () => {
  it('reads the case list AXON returns when a conversation has several cases', () => {
    const many = {selection_required: true, cases: [{case_id: 'a', case_number: 1}, {case_id: 'b', case_number: 2}]}
    expect(chatCases(many)).toEqual(many.cases)
  })
  it('reads the single case AXON selects itself when there is only one', () => {
    const one = {case_id: 'a', case_number: 1, fields: {}}
    expect(chatCases(one)).toEqual([{case_id: 'a', case_number: 1}])
  })
})

describe('uniqueChats', () => {
  it('loads each conversation once even when several held inputs share it', () => {
    expect(uniqueChats([{chat_id: 'a'}, {chat_id: 'b'}, {chat_id: 'a'}])).toEqual(['a', 'b'])
  })
})

describe('validRevision',()=>{
  it('rejects missing or malformed revisions, rather than silently using a legacy write',()=>{
    for(const v of [undefined,null,42,{},'', 'a'.repeat(63), 'z'.repeat(64),'a'.repeat(65)])expect(validRevision(v)).toBe(false)
    expect(validRevision('9a'.repeat(32))).toBe(true)
  })
})
