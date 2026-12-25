import {describe, it, expect} from 'vitest'
import {lifecycleText, requestView} from './aftercareRules'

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
