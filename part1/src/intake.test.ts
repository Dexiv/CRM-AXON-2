import {describe, it, expect} from 'vitest'
import {parseValue, shownSpecs, patchOf, titlesOf, formValues, mergeEdits} from './intake'
import type {Spec, IntakeState} from './intake'

const specs: Spec[] = [
  {id: 'subject', title: 'Тема обращения', type: 'text', max_length: 10},
  {id: 'participants', title: 'Число участников', type: 'number', min: 1, max: 50},
  {id: 'format', title: 'Формат', type: 'choice', values: ['Очно', 'Онлайн']},
  {id: 'callback', title: 'Перезвонить', type: 'boolean'},
  {id: 'event_date', title: 'Дата мероприятия', type: 'date'},
  {id: 'phone', title: 'Телефон', type: 'text', max_length: 60},
]
const state: IntakeState = {id: 'c', case_id: 'k', revision: 1, stage: 'details', mode: 'auto', allowed: ['update', 'handoff'],
  missing: ['participants', 'format'], fields: {subject: 'Семинар'}, version: 1}

describe('parseValue', () => {
  it('turns form strings into the types the server validates', () => {
    expect(parseValue(specs[1], '12')).toEqual({value: 12})
    expect(parseValue(specs[3], 'true')).toEqual({value: true})
    expect(parseValue(specs[2], 'Онлайн')).toEqual({value: 'Онлайн'})
    expect(parseValue(specs[4], '2027-02-01')).toEqual({value: '2027-02-01'})
  })
  it('refuses values the server would refuse, with the field name', () => {
    expect(parseValue(specs[1], '0')).toEqual({error: '«Число участников»: целое число от 1 до 50.'})
    expect(parseValue(specs[1], '2.5')).toHaveProperty('error')
    expect(parseValue(specs[2], 'Заочно')).toHaveProperty('error')
    expect(parseValue(specs[0], 'слишком длинная тема')).toHaveProperty('error')
    expect(parseValue(specs[4], '01.02.2027')).toHaveProperty('error')
    expect(parseValue(specs[0], '  ')).toEqual({error: 'Заполните поле «Тема обращения».'})
  })
})

describe('shownSpecs and patchOf', () => {
  it('shows answered fields and the fields the server asks for, in profile order', () => {
    expect(shownSpecs(specs, state).map(s => s.id)).toEqual(['subject', 'participants', 'format'])
  })
  it('sends only changed, filled values', () => {
    expect(patchOf(specs.slice(0, 3), {subject: 'Семинар', participants: '5', format: ''}, state.fields)).toEqual({patch: {participants: 5}})
  })
  it('removes a saved value the guest cleared instead of submitting the old one', () => {
    expect(patchOf(specs, {subject: ' ', participants: '5'}, {subject: 'Семинар', participants: 5})).toEqual({patch: {subject: null}})
  })
  it('keeps unsaved typing when the form is re-read from the server', () => {
    expect(mergeEdits({participants: 12, subject: 'А'}, {participants: '12', subject: 'Б'}, {participants: 15, subject: 'А'}))
      .toEqual({participants: '15', subject: 'Б'})
  })
  it('stops on the first invalid value', () => {
    expect(patchOf(specs, {participants: '99'}, {})).toEqual({error: '«Число участников»: целое число от 1 до 50.'})
  })
  it('names missing fields by their titles and fills the form from facts', () => {
    expect(titlesOf(specs, ['phone', 'x'])).toEqual(['Телефон', 'x'])
    expect(formValues({callback: false, participants: 3})).toEqual({callback: 'false', participants: '3'})
  })
})
