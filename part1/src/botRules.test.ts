import {describe, it, expect} from 'vitest'
import {greetingProblem, runtimeError, staleGreeting} from './botRules'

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

describe('staleGreeting', () => {
  it('notices that another administrator changed the greeting after it was loaded', () => {
    expect(staleGreeting({updated_at: null}, {updated_at: null})).toBe(false)
    expect(staleGreeting({updated_at: '2026-12-26T10:00:00Z'}, {updated_at: '2026-12-26T10:00:00Z'})).toBe(false)
    expect(staleGreeting({updated_at: null}, {updated_at: '2026-12-26T10:00:00Z'})).toBe(true)
  })
})
