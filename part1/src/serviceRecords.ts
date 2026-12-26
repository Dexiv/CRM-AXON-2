import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
/** E03: due date and team notes of a case, pure helpers for the card. */
export const NOTE_LIMIT = 1000

const pad = (n: number) => String(n).padStart(2, '0')

/** The value of a datetime-local input (the user's local time) as an ISO moment in UTC. */
export function fromLocalInput(value: string): string | null {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)) return null
  const moment = new Date(value)
  return Number.isNaN(moment.getTime()) ? null : moment.toISOString()
}

export function toLocalInput(iso: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

export const noteLeft = (text: string) => NOTE_LIMIT - text.trim().length

export const when = (iso: string) => new Date(iso).toLocaleString(uiFormatLocale(), {dateStyle: 'short', timeStyle: 'short'})

export function dueLabel(due: string | null, overdue: boolean): string {
  if (!due) return uiText("Срок не задан")
  return (overdue ? uiText("Просрочено · ") : uiText("Срок · ")) + when(due)
}
