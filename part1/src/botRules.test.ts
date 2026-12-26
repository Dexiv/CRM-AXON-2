import {describe, it, expect} from 'vitest'
import {greetingProblem, runtimeError, validGreeting} from './botRules'

describe('runtimeError', () => {
  it('explains the short codes of the poller and the channel loop in Russian', () => {
    expect(runtimeError('')).toBeNull()
    expect(runtimeError(null)).toBeNull()
    for (const code of ['network', 'conflict', 'rate_limited', 'token_rejected', 'refused', 'bad_response',
      'channel_unavailable', 'outbound_disabled', 'no_profile']) expect(runtimeError(code)).toMatch(/[а-я]/i)
    expect(runtimeError('hook_403')).toBe('Стенд не принял обновление от Telegram (код ответа 403).')
    expect(runtimeError('OperationalError')).toBe('Внутренняя ошибка стенда (OperationalError).')
  })
})

describe('greetingProblem', () => {
  it('requires a non-empty text within the limit that differs from the saved one', () => {
    expect(greetingProblem('  ', 'старый', 1000)).toBe('Введите текст приветствия.')
    expect(greetingProblem('x'.repeat(1001), 'старый', 1000)).toBe('Не длиннее 1000 символов: сейчас 1001.')
    expect(greetingProblem(' старый ', 'старый', 1000)).toBe('Текст приветствия не изменился.')
    expect(greetingProblem('новый', 'старый', 1000)).toBeNull()
  })
})

describe('validGreeting', () => {
  it('requires a matching channel and an actual CAS token; timestamps alone are not sufficient', () => {
    const g={channel_id:'c1',text:'Hello',default:false,placeholder:'{организация}',preview:'Hello',limit:1000,updated_at:'2026-12-26T10:00:00Z',author:'demo'}
    expect(validGreeting(g,'c1')).toBe(false)
    expect(validGreeting({...g,revision:'a'.repeat(64)},'c1')).toBe(true)
    expect(validGreeting({...g,revision:'b'.repeat(64)},'c1')).toBe(true)
    expect(validGreeting({...g,revision:'z'.repeat(64)},'c1')).toBe(false)
    expect(validGreeting({...g,revision:'a'.repeat(64)},'c2')).toBe(false)
  })
})
