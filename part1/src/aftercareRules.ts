/** AXON 0.77 requests after submission (aftercare): the words for each state; the server decides every step. */
export type Lifecycle = 'current' | 'cancel_pending' | 'change_pending' | 'cancelled' | 'replaced' | 'replacement_pending'
  | 'rejected' | 'withdrawn' | 'reconciling' | 'closed'
export type Snapshot = {state: string, revision: number, offer_id: string | null, kind?: 'cancel' | 'change',
  replacement_case_id?: string | null, case_id?: string}

/** For whoever opens the card, from the queue row (aftercare_state.disposition and the linked case numbers). */
export function lifecycleText(life: Lifecycle | null | undefined, replacedBy: number | null | undefined, replaces: number | null | undefined) {
  switch (life) {
    case 'cancel_pending': return 'Гость просит отменить заявку'
    case 'change_pending': return 'Гость просит изменить заявку' + (replacedBy ? ': замена №' + replacedBy : '')
    case 'cancelled': return 'Отмена одобрена'
    case 'replaced': return 'Заменена заявкой' + (replacedBy ? ' №' + replacedBy : '')
    case 'replacement_pending': return 'Замена заявки' + (replaces ? ' №' + replaces : '') + ' ждёт решения администратора'
    case 'rejected': return 'Изменение отклонено'
    case 'withdrawn': return 'Гость отозвал изменение'
    default: return replaces ? 'Замена заявки №' + replaces : null
  }
}

/** For the administrator, from the case's latest aftercare record. */
export function requestView(s: Snapshot) {
  const headline = s.state === 'draft' ? 'Гость готовит изменённую заявку и ещё не подтвердил её'
    : s.state === 'rejected' ? 'Запрос гостя отклонён'
    : s.state === 'withdrawn' ? 'Гость отозвал запрос'
    : null
  return {headline, decide: s.state === 'pending'}
}
