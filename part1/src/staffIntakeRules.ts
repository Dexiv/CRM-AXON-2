import {t as uiText} from './i18n/locale'
/** E01: pure helpers of the staff intake form and of the staff record in the case card. */
export type IntakeField = {id: string, title: string, type: string, values?: string[], min?: number, max?: number, max_length?: number, private?: boolean}
export type FormValues = Record<string, string | boolean>
export type Facts = Record<string, string | number | boolean>
export type IntakeEntry = {kind: 'created' | 'amended' | 'submitted', revision: number, reason?: string, changed?: string[], author: string | null, created_at: string}
export type IntakeRecord = {case_id: string, staff: false} | {case_id: string, staff: true, chat_id: string, source: string, source_title: string,
  author: string | null, created_at: string, revision: number, facts: Facts, comment: string, submitted_revision: number,
  submitted_facts: Facts, needs_resubmission: boolean, customer_new: boolean, entries: IntakeEntry[], case_number?: number, duplicate?: boolean,
  /** Fields of the version the conversation is pinned to: a correction is validated against them. */
  fields: IntakeField[]}

export const SOURCES: Record<string, string> = {get phone(){return uiText("Телефон")}, get visit(){return uiText("Визит")}, get channel(){return uiText("Канал")}}
const TEXT_LIMIT = 500

function typed(field: IntakeField, raw: string): {value?: string | number, error?: string} {
  const text = raw.trim()
  if (field.type === 'number') {
    if (!/^-?\d+$/.test(text)) return {error: field.title + uiText(": целое число.")}
    const n = Number(text)
    if ((field.min !== undefined && n < field.min) || (field.max !== undefined && n > field.max))
      return {error: `${field.title}${uiText(": от ")}${field.min}${uiText(" до ")}${field.max}.`}
    return {value: n}
  }
  if (field.type === 'choice') return field.values?.includes(text) ? {value: text} : {error: field.title + uiText(": выберите значение из списка.")}
  if (field.type === 'datetime') {
    const moment = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(text) ? new Date(text) : null
    return moment && !isNaN(moment.getTime()) ? {value: moment.toISOString()} : {error: field.title + uiText(": дата и время.")}
  }
  if (field.type === 'date') return /^\d{4}-\d{2}-\d{2}$/.test(text) ? {value: text} : {error: field.title + uiText(": дата в формате ГГГГ-ММ-ДД.")}
  const limit = field.max_length ?? TEXT_LIMIT
  return text.length <= limit ? {value: text} : {error: `${field.title}${uiText(": не длиннее ")}${limit}${uiText(" символов.")}`}
}

/** Typed facts for the server; an empty field or an unchecked box is left out. The first error names its field. */
export function factsFromForm(fields: IntakeField[], values: FormValues): {facts: Facts, error?: string} {
  const facts: Facts = {}
  for (const field of fields) {
    const raw = values[field.id]
    if (field.type === 'boolean') { if (raw === true) facts[field.id] = true; continue }
    if (typeof raw !== 'string' || !raw.trim()) continue
    const {value, error} = typed(field, raw)
    if (error) return {facts, error}
    facts[field.id] = value!
  }
  return {facts}
}

const pad = (n: number) => String(n).padStart(2, '0')
/** A stored moment in the format of a datetime-local input, in the browser's time zone. */
function localInput(value: string) {
  const d = new Date(value)
  return isNaN(d.getTime()) ? value : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export function formFromFacts(fields: IntakeField[], facts: Facts): FormValues {
  return Object.fromEntries(fields.map(f => {
    const value = facts[f.id]
    if (f.type === 'boolean') return [f.id, value === true]
    if (value === undefined) return [f.id, '']
    return [f.id, f.type === 'datetime' ? localInput(String(value)) : String(value)]
  }))
}

export function intakeStatus(r: {revision: number, submitted_revision: number, needs_resubmission: boolean}) {
  return r.needs_resubmission
    ? `${uiText("Изменено после подачи: текущая редакция ")}${r.revision}${uiText(", подана редакция ")}${r.submitted_revision}${uiText(" — нужна новая подача")}`
    : `${uiText("Подана редакция ")}${r.submitted_revision}${uiText(" · подтверждения гостя нет")}`
}
