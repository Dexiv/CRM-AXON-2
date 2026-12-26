import {t as uiText} from './i18n/locale'
/** Guest form of a universal schema v2 profile (C01): update with the current revision, then submit. No price. */

export type Spec = {id: string, title: string, type: 'text' | 'number' | 'date' | 'datetime' | 'boolean' | 'choice',
  max_length?: number, min?: number, max?: number, values?: string[]}
export type Facts = Record<string, string | number | boolean>
export type IntakeState = {id: string, case_id: string, revision: number, stage: string, mode: string, allowed: string[],
  missing: string[], fields: Facts, submission?: string, version: number}

/** The form string of one field as the typed value the server validates, or a Russian reason. */
export function parseValue(spec: Spec, raw: string): {value: string | number | boolean} | {error: string} {
  const text = raw.trim()
  if (!text) return {error: uiText("Заполните поле «") + spec.title + '».'}
  if (spec.type === 'boolean') return text === 'true' || text === 'false' ? {value: text === 'true'} : {error: uiText("Выберите «да» или «нет» в поле «") + spec.title + '».'}
  if (spec.type === 'number') {
    const n = Number(text)
    if (!Number.isInteger(n) || n < (spec.min ?? -Infinity) || n > (spec.max ?? Infinity))
      return {error: '«' + spec.title + uiText("»: целое число от ") + spec.min + uiText(" до ") + spec.max + '.'}
    return {value: n}
  }
  if (spec.type === 'choice') return spec.values?.includes(text) ? {value: text} : {error: uiText("Выберите значение из списка в поле «") + spec.title + '».'}
  if (spec.type === 'date') return /^\d{4}-\d{2}-\d{2}$/.test(text) ? {value: text} : {error: '«' + spec.title + uiText("»: дата в формате ГГГГ-ММ-ДД.")}
  if (spec.max_length && text.length > spec.max_length) return {error: '«' + spec.title + uiText("»: не длиннее ") + spec.max_length + uiText(" символов.")}
  return {value: text}
}

/** Fields the guest sees now: those already answered and those the server asks for. */
export const shownSpecs = (specs: Spec[], state: IntakeState) =>
  specs.filter(s => s.id in state.fields || state.missing.includes(s.id))

export const formValues = (facts: Facts): Record<string, string> =>
  Object.fromEntries(Object.entries(facts).map(([k, v]) => [k, String(v)]))

/** Server values for the form, keeping what the guest typed but had not saved yet. */
export function mergeEdits(previous: Facts, typed: Record<string, string>, next: Facts) {
  const saved = formValues(previous)
  const edited = Object.entries(typed).filter(([k, v]) => v !== (saved[k] ?? ''))
  return {...formValues(next), ...Object.fromEntries(edited)}
}

export type Patch = Record<string, string | number | boolean | null>

/** Changed values of the shown fields; a cleared saved value is removed (null), the first invalid one stops the update. */
export function patchOf(specs: Spec[], values: Record<string, string>, facts: Facts): {patch: Patch} | {error: string} {
  const patch: Patch = {}
  for (const spec of specs) {
    const raw = values[spec.id] ?? ''
    if (!raw.trim()) {
      if (spec.id in facts) patch[spec.id] = null
      continue
    }
    const parsed = parseValue(spec, raw)
    if ('error' in parsed) return parsed
    if (facts[spec.id] !== parsed.value) patch[spec.id] = parsed.value
  }
  return {patch}
}

export const titlesOf = (specs: Spec[], keys: string[]) => keys.map(k => specs.find(s => s.id === k)?.title ?? k)
