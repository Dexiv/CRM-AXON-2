import {describe, it, expect} from 'vitest'
import {
  updateRate, setPackagePrice, addStop, removeStop, moveField, addCustomField, removeField, updateField,
  setRequired, valueUsage, catalogChanges, fieldChanges,
} from './terms'
import type {Catalog, ContractMap, FieldSpec} from './terms'

const CATALOG: Catalog = {
  twin: {stock: 3, label: 'Twin', terms: 'Без завтрака', category: 'Twin', adults: 2, stop_dates: [], nightly: '4500.00'},
  family: {stock: 1, label: 'Family', terms: 'Пакет', category: 'Family', adults: 4, stop_dates: ['2027-01-07'], packages: {'2': '15000.00'}},
}
const FIELDS: FieldSpec[] = [
  {id: 'check_in', title: 'Заезд', type: 'date', required: ['search', 'quote', 'request']},
  {id: 'category', title: 'Категория', type: 'choice', required: [], values: ['Twin', 'Double', 'Family']},
  {id: 'custom_note', title: 'Пожелания', type: 'text', required: [], max_length: 200},
]
const CONTRACT: ContractMap = {
  check_in: {type: 'date', required: ['quote', 'request', 'search'], optional: false},
  category: {type: 'choice', required: [], optional: false},
}
const frozen = JSON.stringify([CATALOG, FIELDS])

describe('catalog', () => {
  it('updates one rate without touching the others', () => {
    const c = updateRate(CATALOG, 'twin', {stock: 5, nightly: '4800.00'})
    expect(c.twin).toMatchObject({stock: 5, nightly: '4800.00'})
    expect(c.family).toBe(CATALOG.family)
    expect(JSON.stringify([CATALOG, FIELDS])).toBe(frozen)
  })

  it('sets a package price for a number of nights', () => {
    expect(setPackagePrice(CATALOG, 'family', '2', '16000.00').family.packages).toEqual({'2': '16000.00'})
  })

  it('adds a stop date once, keeps dates sorted and removes it', () => {
    let c = addStop(CATALOG, 'family', '2027-01-03')
    c = addStop(c, 'family', '2027-01-03')
    expect(c.family.stop_dates).toEqual(['2027-01-03', '2027-01-07'])
    expect(removeStop(c, 'family', '2027-01-07').family.stop_dates).toEqual(['2027-01-03'])
  })

  it('names the rates that still use a category value', () => {
    expect(valueUsage(CATALOG, 'Family')).toEqual(['family'])
    expect(valueUsage(CATALOG, 'Double')).toEqual([])
  })

  it('lists changed rates', () => {
    expect(catalogChanges(CATALOG, updateRate(CATALOG, 'twin', {stock: 4}))).toEqual(['twin'])
    expect(catalogChanges(CATALOG, CATALOG)).toEqual([])
    expect(catalogChanges(undefined, CATALOG)).toEqual(['twin', 'family'])
  })
})

describe('fields', () => {
  it('reorders fields', () => {
    expect(moveField(FIELDS, 'category', -1).map(f => f.id)).toEqual(['category', 'check_in', 'custom_note'])
    expect(moveField(FIELDS, 'check_in', -1)).toBe(FIELDS)
  })

  it('adds an own field with the custom_ prefix and valid defaults for its type', () => {
    for (const type of ['text', 'number', 'date', 'boolean', 'choice'] as const) {
      const added = addCustomField(FIELDS, 'Ранний заезд', type).at(-1)!
      expect(added.id).toMatch(/^custom_[a-z0-9_]{1,40}$/)
      expect(added).toMatchObject({title: 'Ранний заезд', type, required: []})
      if (type === 'text') expect(added.max_length).toBeGreaterThan(0)
      if (type === 'number') expect(added.min).toBeLessThanOrEqual(added.max!)
      if (type === 'choice') expect(added.values!.length).toBeGreaterThan(0)
    }
  })

  it('removes only own fields', () => {
    expect(removeField(FIELDS, 'custom_note', CONTRACT).map(f => f.id)).toEqual(['check_in', 'category'])
    expect(() => removeField(FIELDS, 'check_in', CONTRACT)).toThrow('system_field')
  })

  it('updates a field without changing its id or type', () => {
    const f = updateField(FIELDS, 'category', {title: 'Тип номера', values: ['Twin', 'Family']})
    expect(f[1]).toMatchObject({id: 'category', type: 'choice', title: 'Тип номера', values: ['Twin', 'Family']})
  })

  it('cannot weaken a system requirement but can add one', () => {
    expect(setRequired(FIELDS, 'check_in', 'search', false, CONTRACT)[0].required).toContain('search')
    expect(setRequired(FIELDS, 'category', 'quote', true, CONTRACT)[1].required).toEqual(['quote'])
    expect(setRequired(FIELDS, 'custom_note', 'request', true, CONTRACT)[2].required).toEqual(['request'])
  })

  it('reports added, removed, changed fields and order', () => {
    const after = moveField(updateField(addCustomField(removeField(FIELDS, 'custom_note', CONTRACT), 'Новое', 'text'), 'check_in', {title: 'Дата заезда'}), 'category', -1)
    const d = fieldChanges(FIELDS, after)
    expect(d.removed).toEqual(['custom_note'])
    expect(d.added).toHaveLength(1)
    expect(d.changed).toEqual(['check_in'])
    expect(d.orderChanged).toBe(true)
  })
})
