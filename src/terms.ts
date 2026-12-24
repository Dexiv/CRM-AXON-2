/**
 * Editing operations for catalog rows and profile fields.
 *
 * The adapter contract (system fields, their types and minimum requirements, catalog
 * keys tied to the policy) is enforced by the server validator; these helpers only
 * keep the editor from offering changes the contract forbids.
 */
export type Stage = 'search' | 'quote' | 'request'
export type FieldType = 'text' | 'number' | 'date' | 'datetime' | 'boolean' | 'choice'
export type FieldSpec = {
  id: string, title: string, type: FieldType, required: Stage[]
  max_length?: number, min?: number, max?: number, values?: string[]
}
export type Rate = {
  stock: number, label: string, terms: string
  category?: string, adults?: number, stop_dates?: string[], nightly?: string
  packages?: Record<string, string>, package_terms?: Record<string, string>
  service?: string, kind?: string, session_id?: string | null, unit?: string
}
export type Catalog = Record<string, Rate>
export type ContractMap = Record<string, {type: string, required: string[], optional: boolean}>

export const STAGES: Stage[] = ['search', 'quote', 'request']

export function updateRate(catalog: Catalog, key: string, patch: Partial<Rate>): Catalog {
  return {...catalog, [key]: {...catalog[key], ...patch}}
}

export function setPackagePrice(catalog: Catalog, key: string, nights: string, amount: string): Catalog {
  return updateRate(catalog, key, {packages: {...catalog[key].packages, [nights]: amount}})
}

export function addStop(catalog: Catalog, key: string, day: string): Catalog {
  const stops = catalog[key].stop_dates ?? []
  return stops.includes(day) ? catalog : updateRate(catalog, key, {stop_dates: [...stops, day].sort()})
}

export function removeStop(catalog: Catalog, key: string, day: string): Catalog {
  return updateRate(catalog, key, {stop_dates: (catalog[key].stop_dates ?? []).filter(d => d !== day)})
}

export function valueUsage(catalog: Catalog, value: string): string[] {
  return Object.keys(catalog).filter(key => catalog[key].category === value)
}

export function catalogChanges(before: Catalog | undefined, after: Catalog): string[] {
  return Object.keys(after).filter(key => JSON.stringify(before?.[key]) !== JSON.stringify(after[key]))
}

export function moveField(fields: FieldSpec[], id: string, delta: number): FieldSpec[] {
  const i = fields.findIndex(f => f.id === id)
  const j = i + delta
  if (i < 0 || j < 0 || j >= fields.length) return fields
  const next = [...fields]
  ;[next[i], next[j]] = [next[j], next[i]]
  return next
}

const DEFAULTS: Record<FieldType, Partial<FieldSpec>> = {
  text: {max_length: 200}, number: {min: 0, max: 100}, date: {}, datetime: {}, boolean: {},
  choice: {values: ['Вариант 1']},
}

export function addCustomField(fields: FieldSpec[], title: string, type: FieldType): FieldSpec[] {
  const taken = new Set(fields.map(f => f.id))
  let id = ''
  do { id = 'custom_' + crypto.randomUUID().replace(/-/g, '').slice(0, 8) } while (taken.has(id))
  return [...fields, {id, title, type, required: [], ...DEFAULTS[type]}]
}

export function removeField(fields: FieldSpec[], id: string, contract: ContractMap): FieldSpec[] {
  if (id in contract) throw Error('system_field')
  return fields.filter(f => f.id !== id)
}

export function updateField(fields: FieldSpec[], id: string, patch: Partial<Omit<FieldSpec, 'id' | 'type'>>): FieldSpec[] {
  return fields.map(f => f.id === id ? {...f, ...patch} : f)
}

export function setRequired(fields: FieldSpec[], id: string, stage: Stage, on: boolean, contract: ContractMap): FieldSpec[] {
  const minimum = contract[id]?.required ?? []
  if (!on && minimum.includes(stage)) return fields
  return fields.map(f => {
    if (f.id !== id) return f
    const set = new Set(f.required)
    if (on) set.add(stage); else set.delete(stage)
    return {...f, required: STAGES.filter(s => set.has(s))}
  })
}

export type FieldDiff = {added: string[], removed: string[], changed: string[], orderChanged: boolean}

export function fieldChanges(before: FieldSpec[] | undefined, after: FieldSpec[]): FieldDiff {
  const old = new Map((before ?? []).map(f => [f.id, f]))
  const now = new Set(after.map(f => f.id))
  const kept = after.filter(f => old.has(f.id)).map(f => f.id)
  return {
    added: after.filter(f => !old.has(f.id)).map(f => f.id),
    removed: (before ?? []).filter(f => !now.has(f.id)).map(f => f.id),
    changed: after.filter(f => old.has(f.id) && JSON.stringify(old.get(f.id)) !== JSON.stringify(f)).map(f => f.id),
    orderChanged: JSON.stringify((before ?? []).map(f => f.id).filter(id => now.has(id))) !== JSON.stringify(kept),
  }
}
