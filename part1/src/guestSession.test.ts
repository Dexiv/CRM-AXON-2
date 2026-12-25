import {describe, it, expect} from 'vitest'
import {newOpeningKey, phaseOf, saveOpening, loadOpening, clearOpening, forgetTabOpenings, formOf, draftOfV1, draftOfV2, anyChat} from './guestSession'

function memory(): Storage {
  const data = new Map<string, string>()
  return {getItem: k => data.get(k) ?? null, setItem: (k, v) => { data.set(k, v) }, removeItem: k => { data.delete(k) },
    clear: () => data.clear(), key: i => [...data.keys()][i] ?? null, get length() { return data.size }} as Storage
}

describe('opening key', () => {
  it('is 32 random bytes as lowercase hex, new each time', () => {
    const a = newOpeningKey(), b = newOpeningKey()
    expect(a).toMatch(/^[0-9a-f]{64}$/)
    expect(a).not.toBe(b)
  })
})

describe('stored opening', () => {
  it('is kept per organization and profile, in the tab or on the device', () => {
    const tab = memory(), device = memory(), k1 = 'a'.repeat(64), k2 = 'b'.repeat(64)
    saveOpening({tab, device}, '/api/nomad-lab', 'hotel', k1, false)
    saveOpening({tab, device}, '/api/nomad-lab', 'sport', k2, true)
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'hotel')).toEqual({key: k1, remember: false})
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'sport')).toEqual({key: k2, remember: true})
    expect(loadOpening({tab, device}, '/api/steppe-hostel', 'hotel')).toBeNull()
    clearOpening({tab, device}, '/api/nomad-lab', 'sport')
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'sport')).toBeNull()
  })
  it('ignores a damaged value', () => {
    const tab = memory(), device = memory()
    tab.setItem('axon.opening:/api/nomad-lab:hotel', 'not-a-key')
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'hotel')).toBeNull()
  })
})

describe('forgetTabOpenings', () => {
  it('forgets the drafts of this tab on sign-out, keeps the ones remembered on the device and other data', () => {
    const tab = memory(), device = memory(), k = 'c'.repeat(64)
    saveOpening({tab, device}, '/api/nomad-lab', 'hotel', k, false)
    saveOpening({tab, device}, '/api/nomad-lab', 'sport', k, true)
    tab.setItem('other', 'x')
    forgetTabOpenings(tab)
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'hotel')).toBeNull()
    expect(loadOpening({tab, device}, '/api/nomad-lab', 'sport')).toEqual({key: k, remember: true})
    expect(tab.getItem('other')).toBe('x')
  })
})

describe('phaseOf', () => {
  it('puts a restored dialogue back on its step', () => {
    expect(phaseOf('intake', 'auto', false)).toBe('start')
    expect(phaseOf('offered', 'auto', true)).toBe('offered')
    expect(phaseOf('offered', 'auto', false)).toBe('start')
    expect(phaseOf('requested', 'auto', true)).toBe('submitted')
    expect(phaseOf('requested', 'waiting', true)).toBe('waiting')
    expect(phaseOf('intake', 'human', false)).toBe('waiting')
  })
})

describe('formOf', () => {
  it('puts the restored facts back into the hotel form', () => {
    expect(formOf({check_in: '2027-01-07', check_out: '2027-01-09', adults: 2, category: 'Twin', children_ages: 'none', rooms: 1}))
      .toEqual({start: '2027-01-07', end: '2027-01-09', count: 2, category: 'Twin', children: 'none'})
  })
  it('puts the restored facts back into the sport form, and leaves out what is missing', () => {
    expect(formOf({kind: 'class', participants: 3, service: 'yoga', session_id: 'slot-2'}))
      .toEqual({kind: 'class', count: 3, service: 'yoga', session: 'slot-2'})
    expect(formOf({})).toEqual({})
  })
})

describe('which reopened chats come back', () => {
  it('the hotel and sport page: only a draft before submission that the assistant leads', () => {
    expect(draftOfV1('intake', 'auto')).toBe(true)
    expect(draftOfV1('offered', 'auto')).toBe(true)
    expect(draftOfV1('requested', 'auto')).toBe(false)
    expect(draftOfV1('offered', 'waiting')).toBe(false)
  })
  it('the schema v2 form: any stage before submission while the assistant leads', () => {
    expect(draftOfV2('details', 'auto')).toBe(true)
    expect(draftOfV2('submitted', 'auto')).toBe(false)
    expect(draftOfV2('details', 'human')).toBe(false)
  })
  it('the web chat: the whole conversation, also after submission and with staff', () => {
    expect(anyChat('requested', 'human')).toBe(true)
  })
})
