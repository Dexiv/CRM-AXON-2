import {describe, it, expect} from 'vitest'
import {bookingLabel, bookingActions} from './booking'
import type {Booking} from './booking'

const base: Booking = {status: 'none', source: null, reference: null, system: null, by: null, at: null, reason: null, open: []}

describe('bookingLabel', () => {
  it('names every state in words', () => {
    expect(bookingLabel(base)).toBe('Бронь не подтверждена')
    expect(bookingLabel({...base, status: 'confirmed', source: 'staff', reference: 'EX-1', by: 'demo'})).toBe('Подтверждена сотрудником · № EX-1 · demo')
    expect(bookingLabel({...base, status: 'confirmed', source: 'supplier', reference: 'R-7'})).toBe('Подтверждена у поставщика · № R-7')
    expect(bookingLabel({...base, status: 'unresolved'})).toBe('Резерв у поставщика без результата — нужна сверка')
    expect(bookingLabel({...base, status: 'failed'})).toBe('Резерв не удался — бронь не подтверждена')
  })
  it('marks a simulated booking of the stand', () => {
    expect(bookingLabel({...base, status: 'confirmed', source: 'staff', reference: 'EX-1', by: 'demo', system: 'fixture'}))
      .toBe('Подтверждена сотрудником · № EX-1 · demo · имитация стенда')
  })
})

describe('bookingActions', () => {
  const op = (state: string, stalled: boolean) => ({id: 'o1', kind: 'reserve', state, created_at: '', stalled})
  it('offers a confirmation only to the administrator of a submitted request without a booking', () => {
    expect(bookingActions(base, {admin: true, submitted: true})).toEqual({confirm: true, open: []})
    expect(bookingActions(base, {admin: false, submitted: true}).confirm).toBe(false)
    expect(bookingActions(base, {admin: true, submitted: false}).confirm).toBe(false)
    expect(bookingActions({...base, status: 'confirmed'}, {admin: true, submitted: true}).confirm).toBe(false)
    // The core refuses a new confirmation once any booking operation exists, a failed one included (operation_exists).
    expect(bookingActions({...base, status: 'failed'}, {admin: true, submitted: true}).confirm).toBe(false)
    // aftercare_state.available: no booking while the guest's request is open or once the request is cancelled or replaced.
    expect(bookingActions(base, {admin: true, submitted: true, blocked: true}).confirm).toBe(false)
  })
  it('a stalled pending reserve may be marked unknown, an unknown one resolved; a fresh one waits', () => {
    const b = {...base, status: 'unresolved' as const, open: [op('pending', false), op('pending', true), op('unknown', true)]}
    expect(bookingActions(b, {admin: true, submitted: true}).open.map(o => o.action)).toEqual([null, 'mark_unknown', 'resolve'])
    expect(bookingActions(b, {admin: false, submitted: true}).open.every(o => o.action === null)).toBe(true)
  })
})
