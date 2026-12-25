import {describe, it, expect} from 'vitest'
import {factsFromForm, formFromFacts, intakeStatus, SOURCES} from './staffIntakeRules'
import type {IntakeField} from './staffIntakeRules'

const fields: IntakeField[] = [
  {id: 'check_in', title: 'Заезд', type: 'date'},
  {id: 'adults', title: 'Взрослых', type: 'number', min: 1, max: 12},
  {id: 'category', title: 'Категория', type: 'choice', values: ['Twin', 'Double']},
  {id: 'callback', title: 'Перезвонить', type: 'boolean'},
  {id: 'children_ages', title: 'Дети', type: 'text', max_length: 23},
]

describe('factsFromForm', () => {
  it('types the values and leaves empty fields out', () => {
    expect(factsFromForm(fields, {check_in: '2027-01-10', adults: '2', category: '', callback: true, children_ages: ' none '}))
      .toEqual({facts: {check_in: '2027-01-10', adults: 2, callback: true, children_ages: 'none'}})
  })

  it('an unchecked box is not a fact', () => {
    expect(factsFromForm(fields, {callback: false})).toEqual({facts: {}})
  })

  it('names the first field that the server would refuse', () => {
    expect(factsFromForm(fields, {adults: '0'}).error).toBe('Взрослых: от 1 до 12.')
    expect(factsFromForm(fields, {adults: '2.5'}).error).toBe('Взрослых: целое число.')
    expect(factsFromForm(fields, {children_ages: 'x'.repeat(24)}).error).toBe('Дети: не длиннее 23 символов.')
    expect(factsFromForm(fields, {category: 'Suite'}).error).toBe('Категория: выберите значение из списка.')
  })
})

describe('formFromFacts', () => {
  it('puts saved facts back into the form, so a correction starts from the current revision', () => {
    expect(formFromFacts(fields, {adults: 2, callback: true, check_in: '2027-01-10'}))
      .toEqual({check_in: '2027-01-10', adults: '2', category: '', callback: true, children_ages: ''})
  })
})

describe('intakeStatus', () => {
  it('says in words whether the current revision is the submitted one', () => {
    expect(intakeStatus({revision: 1, submitted_revision: 1, needs_resubmission: false}))
      .toBe('Подана редакция 1 · подтверждения гостя нет')
    expect(intakeStatus({revision: 2, submitted_revision: 1, needs_resubmission: true}))
      .toBe('Изменено после подачи: текущая редакция 2, подана редакция 1 — нужна новая подача')
  })

  it('names every source', () => {
    expect(SOURCES).toEqual({phone: 'Телефон', visit: 'Визит', channel: 'Канал'})
  })
})

describe('datetime fields', () => {
  const arrival = {id: 'arrival', title: 'Прибытие', type: 'datetime'}
  it('sends a local date and time as an ISO moment with its offset', () => {
    const {facts, error} = factsFromForm([arrival], {arrival: '2027-02-01T14:00'})
    expect(error).toBeUndefined()
    expect(facts.arrival).toBe(new Date('2027-02-01T14:00').toISOString())
  })
  it('names the field when the value is not a date and time', () => {
    expect(factsFromForm([arrival], {arrival: 'завтра'}).error).toBe('Прибытие: дата и время.')
  })
  it('shows a stored moment back in the local input format', () => {
    const stored = new Date('2027-02-01T14:00').toISOString()
    expect(formFromFacts([arrival], {arrival: stored}).arrival).toBe('2027-02-01T14:00')
  })
})
