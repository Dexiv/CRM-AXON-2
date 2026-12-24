import {useEffect, useState} from 'react'
import {api, root} from './api'
import type {Notifications as Data} from './api'
import {when} from './serviceRecords'
import type {Run} from './shared'

type Props = {fetch: Run, stamp: string, overdueOnly: boolean, toggleOverdue: () => void}

/** E03: in-app notifications of the queue screen. Counted by the server on the rows the user may open. */
export function Notifications({fetch, stamp, overdueOnly, toggleOverdue}: Props) {
  const [data, setData] = useState<Data>()
  useEffect(() => { fetch(async () => setData(await api<Data>(root + '/part1/notifications'))) }, [stamp])
  if (!data) return null
  return <section className="row notifications" aria-label="Уведомления">
    <span>Назначено мне: <b>{data.assigned}</b></span>
    <span className={data.overdue ? 'overdue' : undefined}>Мои просроченные: <b>{data.overdue}</b></span>
    <button aria-pressed={overdueOnly} onClick={toggleOverdue}>{overdueOnly ? 'Показать все заявки' : 'Только просроченные'}</button>
    {data.handed.length > 0 && <details><summary>Передано мне · {data.handed.length}</summary>
      {data.handed.map(h => <p key={h.chat_id + h.created_at}><small>{when(h.created_at)} · от {h.by ?? 'системы'} · разговор {h.chat_id.slice(0, 8)}, заявок: {h.cases}</small></p>)}
    </details>}
  </section>
}
