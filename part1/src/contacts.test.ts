import {describe, it, expect} from 'vitest'
import {contactLine, caseRow} from './contacts'

describe('contactLine', () => {
  it('names a contact taken from an accepted request as the request contact', () => {
    expect(contactLine({contact: 'guest@example.invalid'}, 'case')).toEqual({label: 'Контакт из заявки', value: 'guest@example.invalid'})
  })

  it('names a shared contact as the customer contact, so the two are never confused', () => {
    expect(contactLine({contact: 'shared@example.invalid'}, 'customer')).toEqual({label: 'Общий контакт клиента', value: 'shared@example.invalid'})
  })

  it('shows nothing when the server hid the contact or there is none', () => {
    expect(contactLine({}, null)).toBeNull()
    expect(contactLine(undefined, undefined)).toBeNull()
    expect(contactLine({contact: ''}, 'case')).toBeNull()
  })
})

describe('caseRow', () => {
  const chat = {chat_id: 'c1', mode: 'human', profile: 'sport', version: 2, created_at: '2026-12-24T10:00:00Z', closed_at: null, owner: 'm1'}
  const item = {case_id: 'k1', case_number: 2, stage: 'intake', deal_stage: 'work', deal_review: false, assignee: 'm1',
    updated_at: '2026-12-24T11:00:00Z', chat_id: 'c1', chat_url: '/x'}

  it('builds a queue row from a customer card case and its chat, so the case opens in the same card', () => {
    const row = caseRow(item, [chat], 'Веб-гость')
    expect(row).toMatchObject({id: 'k1', chat_id: 'c1', case_number: 2, version: 2, mode: 'human', assignee: 'm1',
      deal_stage: 'work', customer: 'Веб-гость', closed_at: null})
  })

  it('refuses a case whose chat the page did not return', () => {
    expect(caseRow(item, [], 'Веб-гость')).toBeNull()
  })
})
