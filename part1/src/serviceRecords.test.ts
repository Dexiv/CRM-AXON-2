import {describe, it, expect} from 'vitest'
import {fromLocalInput, toLocalInput, noteLeft, NOTE_LIMIT, dueLabel} from './serviceRecords'

describe('due date input', () => {
  it('a local date and time becomes an ISO moment with a zone and back', () => {
    const iso = fromLocalInput('2027-01-15T09:30')
    expect(iso).toMatch(/Z$/)
    expect(toLocalInput(iso)).toBe('2027-01-15T09:30')
  })
  it('an empty or broken input gives nothing to send', () => {
    expect(fromLocalInput('')).toBeNull()
    expect(fromLocalInput('завтра')).toBeNull()
    expect(toLocalInput(null)).toBe('')
  })
})

describe('notes and labels', () => {
  it('counts the characters left after trimming', () => {
    expect(noteLeft('  abc  ')).toBe(NOTE_LIMIT - 3)
  })
  it('names the state of the due date in words, not only by colour', () => {
    expect(dueLabel(null, false)).toBe('Срок не задан')
    expect(dueLabel('2027-01-15T09:30:00Z', true)).toMatch(/^Просрочено · /)
    expect(dueLabel('2027-01-15T09:30:00Z', false)).toMatch(/^Срок · /)
  })
})
