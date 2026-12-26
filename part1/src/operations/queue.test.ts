import {describe, expect, it} from 'vitest'
import {appendPage, applyPreset, boardGroups, clearFilters, matchesPreset, presets, queueParams} from './queue'

describe('операционная очередь', () => {
  it('пресет ожидания ищет на сервере среди открытых и сохраняет уточнения', () => {
    const before = {...clearFilters, version: '3', search: 'Иван +7', overdue: true}
    const filter = applyPreset(before, presets[1])
    expect(Object.fromEntries(queueParams('hotel', filter))).toEqual({
      profile: 'hotel', closed: '0', limit: '50', mode: 'waiting', version: '3', q: 'Иван +7',
    })
    expect(matchesPreset(filter, presets[1])).toBe(true)
    expect(matchesPreset({...filter, closed: '1'}, presets[1])).toBe(false)
    expect(before.overdue).toBe(true)
  })
  it('у пресета просрочки нет скрытого фильтра по режиму или устаревшего курсора', () => {
    const filter = applyPreset({...clearFilters, mode: 'waiting'}, presets[3])
    expect(queueParams('sport', filter).toString()).toBe('profile=sport&closed=0&limit=50&overdue=1')
    expect(queueParams('sport', filter, 'time|id').get('cursor')).toBe('time|id')
  })
  it('полный сброс возвращает все версии, открытые и закрытые', () => {
    expect(Object.fromEntries(queueParams('hotel', clearFilters))).toEqual({profile: 'hotel', closed: 'all', limit: '50'})
  })
  it('все загруженные заявки попадают на доску, не раскрывая отсутствующий этап', () => {
    const rows = [{deal_stage: null}, {deal_stage: 'new'}, {deal_stage: 'hidden'}]
    const groups = boardGroups([{id: 'new', title: 'Новые'}, {id: 'done', title: 'Завершены'}], rows)
    expect(groups.map(g => [g.id, g.rows.length])).toEqual([['new', 1], ['done', 0], [null, 2]])
    expect(groups[2].rows).toEqual([rows[0], rows[2]])
    expect(boardGroups([], [])).toEqual([])
  })
  it('не дублирует строки между страницами и сохраняет исходный порядок', () => {
    expect(appendPage([{id: 'a', value: 1}, {id: 'b', value: 1}],
      [{id: 'b', value: 2}, {id: 'c', value: 1}])).toEqual([
      {id: 'a', value: 1}, {id: 'b', value: 2}, {id: 'c', value: 1},
    ])
  })
})
