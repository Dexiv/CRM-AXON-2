import {describe, it, expect} from 'vitest'
import {collectionLabel, ownerLabel, splitMessages, visibleFields, confirmation, offerLines, expired, changeLine} from './caseCard'
import type {Form} from './caseCard'

const v2: Form = {schema: 2, fields: [{id: 'subject', title: 'Тема обращения', type: 'text'}, {id: 'phone', title: 'Телефон', type: 'text'}], private: ['phone']}

describe('collection state and owner', () => {
  it('names the collection state apart from the deal stage', () => {
    expect(collectionLabel('offered')).toBe('Предложение выдано')
    expect(collectionLabel('review', v2)).toMatch(/ждём подтверждения/)
    expect(collectionLabel('connection', v2)).toBe('Сбор данных · шаг connection')
  })
  it('tells the viewer whether the dialogue is theirs', () => {
    expect(ownerLabel(null, 'm1')).toBe('Не назначен')
    expect(ownerLabel('m1', 'm1')).toBe('Вы')
    expect(ownerLabel('m2', 'm1')).toBe('Другой сотрудник')
  })
})

describe('splitMessages', () => {
  it('keeps service notes out of the correspondence', () => {
    const r = splitMessages([{seq: 1, author: 'client', body: 'a'}, {seq: 2, author: 'system', body: 'b'}, {seq: 3, author: 'employee', body: 'c'}])
    expect(r.dialogue.map(m => m.seq)).toEqual([1, 3])
    expect(r.notes.map(m => m.seq)).toEqual([2])
  })
})

describe('visibleFields', () => {
  it('never renders the raw contact: the server decides it through contacts', () => {
    expect(visibleFields({contact: 'x@example.invalid', adults: 2}, undefined, {adults: 'Взрослых'}, true))
      .toEqual([{key: 'adults', label: 'Взрослых', value: '2', private: false}])
  })
  it('hides a private value from a viewer who is neither the owner nor an administrator', () => {
    const lines = visibleFields({subject: 'Семинар', phone: '+000'}, v2, {}, false)
    expect(lines).toEqual([{key: 'subject', label: 'Тема обращения', value: 'Семинар', private: false},
      {key: 'phone', label: 'Телефон', value: 'скрыто', private: true}])
    expect(visibleFields({phone: '+000'}, v2, {}, true)[0]).toMatchObject({value: '+000', private: true})
  })
  it('keeps a v2 field that happens to be named contact, as a private value', () => {
    const form: Form = {schema: 2, fields: [{id: 'contact', title: 'Связь', type: 'text'}], private: ['contact']}
    expect(visibleFields({contact: 'x'}, form, {}, true)).toEqual([{key: 'contact', label: 'Связь', value: 'x', private: true}])
  })
  it('marks own fields of a v1 profile as private and shows booleans in words', () => {
    expect(visibleFields({custom_wish: 'тихий', callback: true}, undefined, {}, false).map(l => l.value)).toEqual(['скрыто', 'да'])
  })
})

describe('confirmation', () => {
  const base = {mode: 'auto', stage: 'intake', verified: false, available: [{title: 'Ожидание'}],
    unavailable: [{title: 'Обработаны', blocked_by: 'submission_required'}]}
  it('needs nothing when the server verified the submission', () => {
    expect(confirmation({...base, verified: true})).toEqual({verified: true, reason: null, order: []})
    expect(confirmation({...base, submission: 's1'}).verified).toBe(true)
  })
  it('explains a dialogue taken before confirmation and the allowed order of work', () => {
    const c = confirmation({...base, mode: 'human'})
    expect(c.reason).toMatch(/не может сам запросить расчёт/)
    expect(c.order).toEqual(['Уточните данные у гостя ответом в переписке.', 'Сейчас доступно: Ожидание.', 'Только после подтверждения гостя: Обработаны.'])
  })
  it('puts an unresolved operation first', () => {
    const c = confirmation({...base, operations: [{kind: 'request', state: 'unknown', id: 'o'}]})
    expect(c.reason).toMatch(/не сверен/)
    expect(c.order[0]).toMatch(/сверьте/)
  })
  it('says when data changed after the submission', () => {
    expect(confirmation({...base, stage: 'requested'}).reason).toMatch(/изменились после подачи/)
  })
})

describe('offerLines', () => {
  it('shows the stored basis of a package price, not nights times a nightly rate', () => {
    const lines = offerLines({id: 'o', total: '9000.00', currency: 'KGS', expires_at: '2027-01-01T00:00:00Z', evidence: {
      item: {label: 'Twin · пакет', terms: 'Без оплаты'}, rate_id: 'rate-p', campaign: 'winter',
      calculation: {unit: 'package', quantity: 1, amount: '9000.00', nights: 2, check_in: '2027-01-10', check_out: '2027-01-12'}}})
    expect(lines).toContainEqual(['Основание цены', 'пакет × 1 по 9000.00 KGS'])
    expect(lines).toContainEqual(['Даты', '2027-01-10 — 2027-01-12 · ночей: 2'])
    expect(lines).toContainEqual(['Правило продаж', 'winter'])
    expect(lines.at(-2)).toEqual(['Итого', '9000.00 KGS'])
  })
  it('knows an expired offer', () => {
    expect(expired({expires_at: '2027-01-01T00:00:00Z'}, Date.parse('2027-01-01T00:00:01Z'))).toBe(true)
  })
})

describe('changeLine', () => {
  const name = (id: string) => ({intake: 'Сбор', offered: 'Предложение'}[id] ?? id)
  it('describes an action of this case with its stage change', () => {
    expect(changeLine({actor_id: null, created_at: '', payload: {action: 'quote', from: 'intake', to: 'offered', revision: 2}}, name))
      .toBe('Расчёт · Сбор → Предложение · ревизия 2')
  })
  it('keeps a conversation-wide entry free of another case content', () => {
    expect(changeLine({actor_id: 'a', created_at: '', payload: {action: 'take', scope: 'conversation', mode: 'human'}}, name)).toBe('Сотрудник принял диалог · для всего разговора')
  })
  it('counts related cases only when the server sent them', () => {
    expect(changeLine({actor_id: 'a', created_at: '', payload: {action: 'take', revision: 3, related_cases: ['x']}}, name)).toMatch(/других заявок разговора: 1/)
  })
})
