import {describe, it, expect} from 'vitest'
import {lifecycleText, replacementSummary, requestView} from './aftercareRules'

describe('lifecycleText', () => {
  it('names the state of a submitted request after the guest asked to change it', () => {
    expect(lifecycleText('current', null, null)).toBeNull()
    expect(lifecycleText('cancel_pending', null, null)).toBe('Гость просит отменить заявку')
    expect(lifecycleText('change_pending', 2, null)).toBe('Гость просит изменить заявку: замена №2')
    expect(lifecycleText('cancelled', null, null)).toBe('Отмена одобрена')
    expect(lifecycleText('replaced', 2, null)).toBe('Заменена заявкой №2')
    expect(lifecycleText('replacement_pending', null, 1)).toBe('Замена заявки №1 ждёт решения администратора')
    expect(lifecycleText('current', null, 1)).toBe('Замена заявки №1')
    expect(lifecycleText('rejected', null, 1)).toBe('Изменение отклонено')
    expect(lifecycleText('withdrawn', null, 1)).toBe('Гость отозвал изменение')
  })
})

describe('requestView', () => {
  const snap = (state: string, kind: 'cancel' | 'change' = 'cancel') => ({state, revision: 1, offer_id: 'o', kind, replacement_case_id: kind === 'change' ? 'c2' : null})
  it('lets the administrator decide only a request the guest has confirmed', () => {
    expect(requestView(snap('pending')).decide).toBe(true)
    expect(requestView(snap('draft', 'change')).decide).toBe(false)
    expect(requestView(snap('approved')).decide).toBe(false)
  })
  it('says what happened in words', () => {
    expect(requestView(snap('draft', 'change')).headline).toBe('Гость готовит изменённую заявку и ещё не подтвердил её')
    expect(requestView(snap('rejected')).headline).toBe('Запрос гостя отклонён')
    expect(requestView(snap('withdrawn')).headline).toBe('Гость отозвал запрос')
    expect(requestView({state: 'none', revision: 0, offer_id: null}).headline).toBeNull()
  })
})

describe('replacementSummary', () => {
  const offers = [{id: 'new', total: '30000.00', currency: 'KGS'}, {id: 'old', total: '21600.00', currency: 'KGS'}]
  it('shows the dates and the price the guest confirmed for the replacement', () => {
    expect(replacementSummary({case_number: 2, fields: {check_in: '2027-01-07', check_out: '2027-01-09'}, offer_history: offers,
      operations: [{kind: 'request', state: 'succeeded', offer_id: 'old'}]}))
      .toEqual({title: 'Замена №2', dates: 'заезд 07.01.2027, выезд 09.01.2027', price: '21 600 KGS'})
  })
  it('without a confirmed offer takes the newest quote; without dates says nothing of them', () => {
    expect(replacementSummary({case_number: 3, fields: {service: 'yoga'}, offer_history: offers, operations: []}))
      .toEqual({title: 'Замена №3', dates: null, price: '30 000 KGS'})
    expect(replacementSummary({case_number: 2, fields: {check_in: 'x'}}))
      .toEqual({title: 'Замена №2', dates: null, price: null})
  })
})
