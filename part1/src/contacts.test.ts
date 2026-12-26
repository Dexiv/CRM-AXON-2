import {describe, it, expect} from 'vitest'
import {contactLine, caseRow, caseStageTitle, unconfirmedContact} from './contacts'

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

describe('unconfirmedContact', () => {
  it('shows a v1 guest contact without an accepted request as unconfirmed', () => {
    expect(unconfirmedContact({contact: 'typed@example.invalid'}, null, 1, true)).toEqual({label: 'Неподтверждённый контакт', value: 'typed@example.invalid'})
    expect(unconfirmedContact({contact: 'typed@example.invalid'}, 'customer', 1, true)?.label).toBe('Неподтверждённый контакт')
  })

  it('shows nothing once the request with this contact was accepted', () => {
    expect(unconfirmedContact({contact: 'typed@example.invalid'}, 'case', 1, true)).toBeNull()
  })

  it('hides the value from someone who may not read private fields', () => {
    expect(unconfirmedContact({contact: 'typed@example.invalid'}, null, 1, false)).toEqual({label: 'Неподтверждённый контакт', value: 'скрыто'})
  })

  it('leaves a v2 field called contact to the ordinary field list, and ignores empty values', () => {
    expect(unconfirmedContact({contact: 'x'}, null, 2, true)).toBeNull()
    expect(unconfirmedContact({contact: ' '}, null, 1, true)).toBeNull()
    expect(unconfirmedContact({}, null, 1, true)).toBeNull()
  })
})

describe('caseRow', () => {
  const chat = {chat_id: 'c1', mode: 'human', profile: 'sport', version: 2, created_at: '2026-12-24T10:00:00Z', closed_at: null, owner: 'm1'}
  const item = {case_id: 'k1', case_number: 2, stage: 'intake', deal_stage: 'work', deal_review: false, assignee: 'm1',
    updated_at: '2026-12-24T11:00:00Z', chat_id: 'c1', chat_url: '/x'}

  it('builds a queue row from a customer card case and its chat, so the case opens in the same card', () => {
    const row = caseRow(item, [chat], 'Веб-гость')
    expect(row).toMatchObject({id: 'k1', chat_id: 'c1', case_number: 2, version: 2, mode: 'human', assignee: 'm1',
      deal_stage: 'work', customer: 'Веб-гость', closed_at: null, profile: 'sport'})
  })

  it('uses pinned title, and never guesses a renamed stage from the current profile', () => {
    expect(caseStageTitle({...item, stage_title:'Старое название'})).toBe('Старое название')
    expect(caseStageTitle(item)).toBe('work')
    expect(caseStageTitle({...item, deal_stage:null})).toBe('без этапа')
  })

  it('refuses a case whose returned profile disagrees with its conversation', () => {
    expect(caseRow({...item,profile:'hotel'},[chat],'Guest')).toBeNull()
  })

  it('refuses a case whose chat the page did not return', () => {
    expect(caseRow(item, [], 'Веб-гость')).toBeNull()
  })
})
