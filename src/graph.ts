/**
 * Editing operations for the staff workflow graph.
 *
 * Every operation returns a new graph and keeps the rules of core.pipeline.validate
 * true by construction: a completion requires the guest submission, a loss requires
 * a reason, a reopening from a final stage is administrative, has a reason and leads
 * to an open stage. These are construction aids for the wizard; the server's dry-run
 * check stays the only authority on validity.
 */
import type {Edge, Graph, Role, Stage} from './api'

export type Kind = Stage['kind']
export type EdgePatch = Partial<Pick<Edge, 'roles' | 'fields' | 'evidence' | 'reason_required' | 'when'>>
export type Locks = {evidence: boolean, reason: boolean, roles: boolean}

const BOTH: Role[] = ['employee', 'admin']

function kindOf(g: Graph, id: string): Kind | undefined {
  return g.stages.find(s => s.id === id)?.kind
}

function isFinal(g: Graph, id: string): boolean {
  const kind = kindOf(g, id)
  return kind !== undefined && kind !== 'open'
}

function freshId(g: Graph): string {
  const taken = new Set(g.stages.map(s => s.id))
  for (;;) {
    const id = 's' + crypto.randomUUID().replace(/-/g, '').slice(0, 10)
    if (!taken.has(id)) return id
  }
}

export function locks(g: Graph, e: Edge): Locks {
  return {
    evidence: kindOf(g, e.to) === 'completed',
    reason: kindOf(g, e.to) === 'lost' || isFinal(g, e.from),
    roles: isFinal(g, e.from),
  }
}

function normalize(g: Graph, e: Edge): Edge {
  const lock = locks(g, e)
  const {when, ...rest} = e
  const edge: Edge = {
    ...rest,
    evidence: lock.evidence ? 'submitted' : e.evidence,
    reason_required: lock.reason ? true : e.reason_required,
    roles: lock.roles ? ['admin'] : e.roles,
  }
  return when ? {...edge, when} : edge
}

/** A transition the graph can keep: a final stage may only reopen into an open stage. */
function admissible(g: Graph, e: Edge): boolean {
  return !isFinal(g, e.from) || kindOf(g, e.to) === 'open'
}

export function addStage(g: Graph, title: string, kind: Kind = 'open'): Graph {
  return {...g, stages: [...g.stages, {id: freshId(g), title, kind}]}
}

export function renameStage(g: Graph, id: string, title: string): Graph {
  return {...g, stages: g.stages.map(s => s.id === id ? {...s, title} : s)}
}

export function moveStage(g: Graph, id: string, delta: number): Graph {
  const i = g.stages.findIndex(s => s.id === id)
  const j = i + delta
  if (i < 0 || j < 0 || j >= g.stages.length) return g
  const stages = [...g.stages]
  ;[stages[i], stages[j]] = [stages[j], stages[i]]
  return {...g, stages}
}

export function setInitial(g: Graph, id: string): Graph {
  if (kindOf(g, id) !== 'open') throw Error('initial_must_be_open')
  return {...g, initial: id}
}

export function stageRemovals(g: Graph, id: string): Edge[] {
  return g.transitions.filter(e => e.from === id || e.to === id)
}

export function deleteStage(g: Graph, id: string): Graph {
  if (id === g.initial) throw Error('initial_stage')
  return {
    ...g,
    stages: g.stages.filter(s => s.id !== id),
    transitions: g.transitions.filter(e => e.from !== id && e.to !== id),
  }
}

function withKind(g: Graph, id: string, kind: Kind): Graph {
  if (id === g.initial && kind !== 'open') throw Error('initial_must_be_open')
  return {...g, stages: g.stages.map(s => s.id === id ? {...s, kind} : s)}
}

export function kindRemovals(g: Graph, id: string, kind: Kind): Edge[] {
  const next = withKind(g, id, kind)
  return next.transitions.filter(e => !admissible(next, e))
}

export function setKind(g: Graph, id: string, kind: Kind): Graph {
  const next = withKind(g, id, kind)
  return {
    ...next,
    transitions: next.transitions.filter(e => admissible(next, e)).map(e => normalize(next, e)),
  }
}

export function targets(g: Graph, from: string): string[] {
  const linked = new Set(g.transitions.filter(e => e.from === from).map(e => e.to))
  return g.stages
    .filter(s => s.id !== from && !linked.has(s.id) && (!isFinal(g, from) || s.kind === 'open'))
    .map(s => s.id)
}

export function addTransition(g: Graph, from: string, to: string): Graph {
  if (!targets(g, from).includes(to)) throw Error('target')
  const edge = normalize(g, {from, to, roles: BOTH, fields: [], evidence: 'none', reason_required: false})
  return {...g, transitions: [...g.transitions, edge]}
}

export function updateTransition(g: Graph, index: number, patch: EdgePatch): Graph {
  if (patch.roles && patch.roles.length === 0) throw Error('roles')
  return {
    ...g,
    transitions: g.transitions.map((e, i) => {
      if (i !== index) return e
      const merged: Edge = {...e, ...patch}
      if ('when' in patch && !patch.when) delete merged.when
      return normalize(g, merged)
    }),
  }
}

export function deleteTransition(g: Graph, index: number): Graph {
  return {...g, transitions: g.transitions.filter((_, i) => i !== index)}
}

export type Diff = {
  stagesAdded: Stage[]
  stagesRemoved: Stage[]
  stagesRenamed: {id: string, before: string, after: string}[]
  kindsChanged: {id: string, before: Kind, after: Kind}[]
  initialChanged: {before: string, after: string} | null
  orderChanged: boolean
  transitionsAdded: Edge[]
  transitionsRemoved: Edge[]
  transitionsChanged: {from: string, to: string, fields: string[]}[]
  empty: boolean
}

const key = (e: Edge): string => e.from + '>' + e.to
const COMPARED: (keyof Edge)[] = ['roles', 'fields', 'evidence', 'reason_required', 'when']

function same(a: unknown, b: unknown): boolean {
  const norm = (v: unknown): string => JSON.stringify(Array.isArray(v) ? [...v].sort() : v ?? null)
  return norm(a) === norm(b)
}

export function diff(published: Graph | null, draft: Graph): Diff {
  const before = published ?? {initial: draft.initial, stages: [], transitions: []}
  const oldStages = new Map(before.stages.map(s => [s.id, s]))
  const newIds = new Set(draft.stages.map(s => s.id))
  const oldEdges = new Map(before.transitions.map(e => [key(e), e]))
  const newEdges = new Set(draft.transitions.map(key))
  const kept = draft.stages.filter(s => oldStages.has(s.id))
  const result = {
    stagesAdded: draft.stages.filter(s => !oldStages.has(s.id)),
    stagesRemoved: before.stages.filter(s => !newIds.has(s.id)),
    stagesRenamed: kept.filter(s => oldStages.get(s.id)!.title !== s.title)
      .map(s => ({id: s.id, before: oldStages.get(s.id)!.title, after: s.title})),
    kindsChanged: kept.filter(s => oldStages.get(s.id)!.kind !== s.kind)
      .map(s => ({id: s.id, before: oldStages.get(s.id)!.kind, after: s.kind})),
    initialChanged: published && published.initial !== draft.initial
      ? {before: published.initial, after: draft.initial} : null,
    orderChanged: JSON.stringify(before.stages.map(s => s.id).filter(id => newIds.has(id)))
      !== JSON.stringify(kept.map(s => s.id)),
    transitionsAdded: draft.transitions.filter(e => !oldEdges.has(key(e))),
    transitionsRemoved: before.transitions.filter(e => !newEdges.has(key(e))),
    transitionsChanged: draft.transitions.filter(e => oldEdges.has(key(e))).flatMap(e => {
      const old = oldEdges.get(key(e))!
      const fields = COMPARED.filter(f => !same(old[f], e[f]))
      return fields.length ? [{from: e.from, to: e.to, fields: fields as string[]}] : []
    }),
  }
  const empty = !result.stagesAdded.length && !result.stagesRemoved.length && !result.stagesRenamed.length
    && !result.kindsChanged.length && !result.initialChanged && !result.orderChanged
    && !result.transitionsAdded.length && !result.transitionsRemoved.length && !result.transitionsChanged.length
  return {...result, empty}
}

export type Step = 'catalog' | 'fields' | 'stages' | 'transitions' | 'rights'
export type Explained = {step: Step | null, text: string, stage?: string, stages?: string[], transition?: number, field?: number}

const CATALOG_TEXT: Record<string, string> = {
  supply_price: 'цена должна быть больше нуля и записана как 1234.00.',
  stock: 'остаток — целое число от 0 до 10000.',
  stop_dates: 'даты остановки продаж не должны повторяться.',
  supply_date: 'дата записана неверно.',
  packages: 'у пакета должна быть хотя бы одна цена.',
  nights: 'число ночей пакета — от 1 до 100.',
  description: 'название и условия тарифа не должны быть пустыми.',
  missing_package_price: 'для акции на фиксированный срок нужна цена пакета на это число ночей.',
  catalog_rates: 'набор тарифов должен совпадать с тарифами политики продаж.',
  session_id: 'у занятия должен быть код сеанса.',
  membership: 'у абонемента не бывает кода сеанса.',
  hotel_fields: 'у тарифа должна быть цена за ночь либо цены пакетов.',
  sport_fields: 'у тарифа не хватает обязательных сведений.',
  rate: 'у тарифа не хватает обязательных сведений.', rate_id: 'недопустимый код тарифа.', catalog: 'в каталоге должно быть от 1 до 100 тарифов.',
  adults: 'число взрослых — от 1 до 12.', stay_dates: 'срок проживания — от 1 до 100 ночей.', package_terms: 'описания пакетов должны совпадать с их ценами.',
}
const FIELD_TEXT: Record<string, string> = {
  category: 'это значение категории используется тарифом каталога. Сначала уберите его из тарифа.',
  service: 'список услуг не согласован с каталогом.', kind: 'вид услуги — только занятие или абонемент.',
  profile_fields: 'поля профиля повреждены.', 'Отсутствует поле адаптера': 'системное поле адаптера нельзя удалять.',
  'От 1 до 100 полей': 'полей должно быть от 1 до 100.',
}
const FIELD_ISSUE: [RegExp, string][] = [
  [/ослаблены условия адаптера/, 'для системного поля нельзя снять обязательность, которую требует адаптер.'],
  [/контракт/, 'у системного поля нельзя менять тип; свои поля начинаются с custom_.'],
  [/диапазон/, 'диапазон выходит за пределы, допустимые адаптером.'],
  [/длина по контракту/, 'длину этого системного поля менять нельзя.'],
  [/повтор/, 'значения или коды повторяются.'],
  [/\.title/, 'название пустое или содержит недопустимые символы.'],
  [/\.values/, 'значение пустое или содержит недопустимые символы.'],
]

const STAGE_TEXT: Record<string, string> = {
  duplicate: 'такое название или код уже есть. Названия этапов не должны повторяться.',
  title: 'название пустое или содержит недопустимые символы.',
  id: 'недопустимый код этапа.',
  kind: 'выберите тип: рабочий, завершение или отказ.',
}
const EDGE_TEXT: Record<string, string> = {
  reference: 'ссылается на этап, которого больше нет.',
  duplicate: 'такой переход уже есть или он ведёт в тот же этап.',
  roles: 'выберите хотя бы одну роль.',
  fields: 'обязательное поле недоступно или указано дважды.',
  evidence: 'для завершения нужна подача гостя.',
  reason_required: 'для отказа нужна причина.',
  reopen: 'возврат из завершённого этапа делает только администратор, с причиной и в рабочий этап.',
  'when.field': 'условие ссылается на поле, которое нельзя проверять.',
  'when.equals': 'значение условия не подходит к полю.',
}

function names(g: Graph, ids: string[]): string {
  return ids.map(id => '«' + (g.stages.find(s => s.id === id)?.title ?? id) + '»').join(', ')
}

export function explainError(result: {error: string, stages: string[]}, g: Graph): Explained {
  const {error, stages} = result
  if (error in CATALOG_TEXT) return {step: 'catalog', text: 'Каталог: ' + CATALOG_TEXT[error]}
  if (error in FIELD_TEXT) return {step: 'fields', text: 'Поля: ' + FIELD_TEXT[error]}
  const field = /^fields\[(\d+)\]/.exec(error)
  if (field) {
    const reason = FIELD_ISSUE.find(([pattern]) => pattern.test(error))?.[1] ?? 'проверьте настройки поля.'
    return {step: 'fields', field: +field[1], text: 'Поле № ' + (+field[1] + 1) + ': ' + reason}
  }
  let m = /^pipeline\.stages\[(\d+)\]\.(.+)$/.exec(error)
  if (m) {
    const stage = g.stages[+m[1]]
    return {step: 'stages', stage: stage?.id, text: 'Этап ' + names(g, stage ? [stage.id] : []) + ': ' + (STAGE_TEXT[m[2]] ?? 'проверьте настройки этапа.')}
  }
  m = /^pipeline\.transitions\[(\d+)\]\.?(.*)$/.exec(error)
  if (m) {
    const index = +m[1]
    const e = g.transitions[index]
    const label = e ? names(g, [e.from]) + ' → ' + names(g, [e.to]) : ''
    return {step: m[2] === 'roles' ? 'rights' : 'transitions', transition: index,
      text: 'Переход ' + label + ': ' + (EDGE_TEXT[m[2]] ?? 'проверьте настройки перехода.')}
  }
  switch (error) {
    case 'pipeline.unreachable':
      return {step: 'stages', stages, text: 'До этапов ' + names(g, stages) + ' нельзя дойти из начального. Добавьте переход к ним или удалите их.'}
    case 'pipeline.no_outcome':
      return {step: 'stages', stages, text: 'Из этапов ' + names(g, stages) + ' нельзя дойти ни до завершения, ни до отказа. Добавьте переход дальше.'}
    case 'pipeline.initial':
      return {step: 'stages', text: 'Начальный этап должен быть рабочим, не завершением и не отказом.'}
    case 'pipeline.stages':
      return {step: 'stages', text: 'В процессе должно быть от 2 до 32 этапов.'}
    case 'pipeline.transitions':
      return {step: 'transitions', text: 'Нужен хотя бы один переход, всего не больше 128.'}
    case 'funnel.hidden':
      return {step: null, text: 'Изменения затрагивают не только процесс. Загрузите сохранённый черновик.'}
    default:
      return {step: null, text: 'Проверьте правила процесса.'}
  }
}

/** The wizard step where an error can be fixed. A dead end waits for the transitions step. */
export function fixStep(error: string): Step {
  if (error in CATALOG_TEXT) return 'catalog'
  if (error in FIELD_TEXT || /^fields\[/.test(error)) return 'fields'
  if (/^pipeline\.transitions\[\d+\]\.roles$/.test(error)) return 'rights'
  if (/^pipeline\.transitions/.test(error) || error === 'pipeline.unreachable' || error === 'pipeline.no_outcome')
    return 'transitions'
  return 'stages'
}
