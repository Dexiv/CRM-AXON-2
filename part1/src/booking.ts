import {t as uiText} from './i18n/locale'
/** AXON 0.77 booking of a case: a supplier reserve or a staff confirmation, apart from the guest's submission. */
export type BookingOp = {id: string, kind: string, state: string, created_at: string, stalled: boolean}
export type Booking = {status: 'none' | 'confirmed' | 'unresolved' | 'failed', source: 'staff' | 'supplier' | null,
  reference: string | null, system: string | null, by: string | null, at: string | null, reason: string | null, open: BookingOp[]}

export function bookingLabel(b: Booking): string {
  if (b.status === 'confirmed') {
    const who = b.source === 'staff' ? uiText("Подтверждена сотрудником") : uiText("Подтверждена у поставщика")
    return [who, b.reference ? '№ ' + b.reference : null, b.source === 'staff' ? b.by : null,
      b.system === 'fixture' ? uiText("имитация стенда") : null].filter(Boolean).join(' · ')
  }
  if (b.status === 'unresolved') return uiText("Резерв у поставщика без результата — нужна сверка")
  if (b.status === 'failed') return uiText("Резерв не удался — бронь не подтверждена")
  return uiText("Бронь не подтверждена")
}

export type OpAction = BookingOp & {action: 'mark_unknown' | 'resolve' | null}

/** What the administrator may do; the server checks it again (axon.confirmations). */
export function bookingActions(b: Booking, who: {admin: boolean, submitted: boolean, blocked?: boolean}) {
  // The core refuses a new confirmation once any booking operation exists, a failed one included (operation_exists).
  const confirm = who.admin && who.submitted && !who.blocked && b.status === 'none'
  const open: OpAction[] = b.open.map(o => ({...o, action: !who.admin ? null
    : o.state === 'unknown' ? 'resolve' : o.state === 'pending' && o.stalled ? 'mark_unknown' : null}))
  return {confirm, open}
}
