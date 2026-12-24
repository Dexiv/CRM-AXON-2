import {describe, it, expect} from 'vitest'
import {
  addStage, renameStage, moveStage, setInitial, setKind, kindRemovals, stageRemovals, deleteStage,
  addTransition, targets, updateTransition, locks, deleteTransition, diff, explainError, fixStep,
} from './graph'
import type {Graph} from './api'

const edge = (from: string, to: string, extra = {}) => ({
  from, to, roles: ['employee', 'admin'] as ('employee' | 'admin')[], fields: [] as string[],
  evidence: 'none' as 'none' | 'submitted', reason_required: false, ...extra,
})

const BASE: Graph = {
  initial: 'new',
  stages: [
    {id: 'new', title: 'Новые', kind: 'open'},
    {id: 'work', title: 'В работе', kind: 'open'},
    {id: 'done', title: 'Обработаны', kind: 'completed'},
    {id: 'lost', title: 'Отказ', kind: 'lost'},
  ],
  transitions: [
    edge('new', 'work'),
    edge('work', 'done', {evidence: 'submitted'}),
    edge('work', 'lost', {reason_required: true}),
    edge('done', 'work', {roles: ['admin'], reason_required: true}),
  ],
}
const frozen = JSON.stringify(BASE)

describe('stages', () => {
  it('adds an open stage with a new stable id and keeps the initial stage', () => {
    const g = addStage(BASE, 'Проверка')
    const added = g.stages[g.stages.length - 1]
    expect(added).toMatchObject({title: 'Проверка', kind: 'open'})
    expect(BASE.stages.map(s => s.id)).not.toContain(added.id)
    expect(added.id).toMatch(/^[a-z][a-z0-9_]{0,47}$/)
    expect(g.initial).toBe('new')
    expect(JSON.stringify(BASE)).toBe(frozen)
  })

  it('never reuses an id even after the stage with that id was deleted', () => {
    const first = addStage(BASE, 'А')
    const id = first.stages[first.stages.length - 1].id
    const again = addStage(deleteStage(first, id), 'Б')
    expect(again.stages[again.stages.length - 1].id).not.toBe(id)
  })

  it('renames without changing the id', () => {
    const g = renameStage(BASE, 'work', 'Обработка')
    expect(g.stages[1]).toEqual({id: 'work', title: 'Обработка', kind: 'open'})
  })

  it('reorders columns without touching the initial stage', () => {
    const g = moveStage(BASE, 'work', -1)
    expect(g.stages.map(s => s.id)).toEqual(['work', 'new', 'done', 'lost'])
    expect(g.initial).toBe('new')
    expect(moveStage(BASE, 'new', -1)).toEqual(BASE)
  })

  it('makes only an open stage initial', () => {
    expect(setInitial(BASE, 'work').initial).toBe('work')
    expect(() => setInitial(BASE, 'done')).toThrow('initial_must_be_open')
  })

  it('lists and removes every transition of a deleted stage', () => {
    expect(stageRemovals(BASE, 'work').map(e => e.from + '>' + e.to))
      .toEqual(['new>work', 'work>done', 'work>lost', 'done>work'])
    const g = deleteStage(BASE, 'work')
    expect(g.stages.map(s => s.id)).toEqual(['new', 'done', 'lost'])
    expect(g.transitions).toEqual([])
  })

  it('refuses to delete the initial stage', () => {
    expect(() => deleteStage(BASE, 'new')).toThrow('initial_stage')
  })

  it('turning a stage final forces evidence on entry and admin reopening on exit', () => {
    const g = setKind(BASE, 'work', 'completed')
    const into = g.transitions.find(e => e.from === 'new' && e.to === 'work')!
    expect(into.evidence).toBe('submitted')
    // Leaving a final stage is a reopening, and a reopening must lead to an open stage:
    // work>done and work>lost go, and so does done>work, because work is no longer open.
    expect(kindRemovals(BASE, 'work', 'completed').map(e => e.from + '>' + e.to))
      .toEqual(['work>done', 'work>lost', 'done>work'])
    expect(g.transitions.filter(e => e.from === 'work')).toEqual([])
  })

  it('refuses to make the initial stage final', () => {
    expect(() => setKind(BASE, 'new', 'lost')).toThrow('initial_must_be_open')
  })
})

describe('transitions', () => {
  it('offers only targets that are neither the source nor already linked', () => {
    expect(targets(BASE, 'work')).toEqual(['new'])
    expect(targets(BASE, 'new')).toEqual(['done', 'lost'])
  })

  it('from a final stage offers only open stages', () => {
    expect(targets(BASE, 'done')).toEqual(['new'])
  })

  it('adds a completion that requires the guest submission', () => {
    const g = addTransition(BASE, 'new', 'done')
    expect(g.transitions[g.transitions.length - 1]).toMatchObject({evidence: 'submitted', reason_required: false})
  })

  it('adds a loss that requires a reason', () => {
    const g = addTransition(BASE, 'new', 'lost')
    expect(g.transitions[g.transitions.length - 1]).toMatchObject({evidence: 'none', reason_required: true})
  })

  it('adds a reopening for the administrator with a reason', () => {
    const g = addTransition(BASE, 'lost', 'new')
    expect(g.transitions[g.transitions.length - 1]).toMatchObject({roles: ['admin'], reason_required: true})
  })

  it('refuses a self loop and a duplicate', () => {
    expect(() => addTransition(BASE, 'work', 'work')).toThrow('target')
    expect(() => addTransition(BASE, 'work', 'done')).toThrow('target')
  })

  it('cannot lift a forced requirement', () => {
    let g = updateTransition(BASE, 1, {evidence: 'none'})
    expect(g.transitions[1].evidence).toBe('submitted')
    g = updateTransition(BASE, 2, {reason_required: false})
    expect(g.transitions[2].reason_required).toBe(true)
    g = updateTransition(BASE, 3, {roles: ['employee', 'admin']})
    expect(g.transitions[3].roles).toEqual(['admin'])
  })

  it('keeps an optional requirement editable', () => {
    const g = updateTransition(BASE, 0, {reason_required: true, roles: ['admin']})
    expect(g.transitions[0]).toMatchObject({reason_required: true, roles: ['admin']})
  })

  it('refuses an empty role list', () => {
    expect(() => updateTransition(BASE, 0, {roles: []})).toThrow('roles')
  })

  it('reports which requirements are locked', () => {
    expect(locks(BASE, BASE.transitions[1])).toEqual({evidence: true, reason: false, roles: false})
    expect(locks(BASE, BASE.transitions[2])).toEqual({evidence: false, reason: true, roles: false})
    expect(locks(BASE, BASE.transitions[3])).toEqual({evidence: false, reason: true, roles: true})
  })

  it('deletes one transition', () => {
    expect(deleteTransition(BASE, 0).transitions.map(e => e.from + '>' + e.to))
      .toEqual(['work>done', 'work>lost', 'done>work'])
  })
})

describe('diff against the published version', () => {
  it('names added, removed, renamed stages and changed transitions', () => {
    let g = renameStage(BASE, 'work', 'Обработка')
    g = addStage(g, 'Проверка')
    g = updateTransition(g, 0, {roles: ['admin']})
    g = deleteTransition(g, 2)
    const d = diff(BASE, g)
    expect(d.stagesAdded.map(s => s.title)).toEqual(['Проверка'])
    expect(d.stagesRenamed).toEqual([{id: 'work', before: 'В работе', after: 'Обработка'}])
    expect(d.transitionsRemoved.map(e => e.from + '>' + e.to)).toEqual(['work>lost'])
    expect(d.transitionsChanged).toEqual([{from: 'new', to: 'work', fields: ['roles']}])
    expect(d.empty).toBe(false)
  })

  it('is empty for an unchanged graph and when there is nothing published', () => {
    expect(diff(BASE, BASE).empty).toBe(true)
    expect(diff(null, BASE).stagesAdded.length).toBe(4)
  })
})

describe('server errors explained at their source', () => {
  it('points a transition error to its transition', () => {
    expect(explainError({error: 'pipeline.transitions[1].evidence', stages: []}, BASE))
      .toMatchObject({step: 'transitions', transition: 1})
  })

  it('points a dead end to the stages that cause it', () => {
    const e = explainError({error: 'pipeline.no_outcome', stages: ['work']}, BASE)
    expect(e).toMatchObject({step: 'stages', stages: ['work']})
    expect(e.text).toContain('В работе')
  })

  it('points a duplicate stage title to the stage', () => {
    expect(explainError({error: 'pipeline.stages[2].duplicate', stages: []}, BASE))
      .toMatchObject({step: 'stages', stage: 'done'})
  })

  it('has a human message for every known error', () => {
    for (const error of ['pipeline.initial', 'pipeline.unreachable', 'pipeline.transitions[0].reopen',
      'pipeline.transitions[0].when.equals', 'pipeline.transitions[0].fields', 'funnel.hidden']) {
      expect(explainError({error, stages: []}, BASE).text).not.toMatch(/pipeline|funnel/)
    }
  })
})

describe('which wizard step must fix an error', () => {
  it('keeps stage errors on the stages step', () => {
    for (const error of ['pipeline.stages[1].duplicate', 'pipeline.initial', 'pipeline.stages'])
      expect(fixStep(error)).toBe('stages')
  })

  it('lets a new stage wait for its transitions: dead ends are fixed on the transitions step', () => {
    expect(fixStep('pipeline.unreachable')).toBe('transitions')
    expect(fixStep('pipeline.no_outcome')).toBe('transitions')
    expect(fixStep('pipeline.transitions[2].evidence')).toBe('transitions')
  })

  it('sends role errors to the rights step', () => {
    expect(fixStep('pipeline.transitions[2].roles')).toBe('rights')
  })

  it('stops at the first step for anything outside the process', () => {
    expect(fixStep('funnel.hidden')).toBe('stages')
    expect(fixStep('something.else')).toBe('stages')
  })
})

describe('catalog and field errors', () => {
  it('sends catalog errors to the catalog step', () => {
    for (const error of ['supply_price', 'stock', 'stop_dates', 'supply_date', 'packages', 'nights', 'description',
      'missing_package_price', 'catalog_rates', 'session_id', 'hotel_fields', 'sport_fields'])
      expect(fixStep(error)).toBe('catalog')
  })

  it('sends field errors, including a category value still used by a rate, to the fields step', () => {
    for (const error of ['fields[2]: контракт', 'fields[0].title', 'Отсутствует поле адаптера', 'category', 'service', 'kind'])
      expect(fixStep(error)).toBe('fields')
  })

  it('explains catalog and field errors without internal codes', () => {
    for (const error of ['supply_price', 'stock', 'missing_package_price', 'fields[1]: ослаблены условия адаптера', 'category'])
      expect(explainError({error, stages: []}, BASE).text).not.toMatch(/supply|fields\[|category|stock/)
    expect(explainError({error: 'fields[1].title', stages: []}, BASE)).toMatchObject({step: 'fields', field: 1})
  })
})
