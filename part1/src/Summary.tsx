import {useEffect, useState} from 'react'
import {api, root} from './api'
import type {Role, SummaryData, Totals} from './api'
import {modeName} from './shared'
import type {Props} from './shared'

type CsvPage = {csv: string, rows: number, next: string | null}
type JournalPage = {records: unknown[], next: string | null}
/** Safety stop for an export loop: far above any stand, and a broken cursor cannot loop for ever. */
const MAX_PAGES = 1000

function save(name: string, text: string, type: string) {
  // A BOM lets a spreadsheet with a Russian locale read the CSV as UTF-8.
  const blob = new Blob([type.startsWith('text/csv') ? '\ufeff' + text : text], {type})
  const link = document.createElement('a')
  const href = URL.createObjectURL(blob)
  link.href = href; link.download = name
  document.body.append(link); link.click(); link.remove()
  setTimeout(() => URL.revokeObjectURL(href), 10000)
}

const money = (t: Totals) => Object.entries(t.totals).map(([c, v]) => v + ' ' + c).join(', ') || '0'

/** E06: numbers of the queue under the same filters and access rules, CSV of every page, JSON journal for the administrator. */
export function Summary({code, run, fetch = run, role, note}: Props & {role: Role, note: (s: string) => void}) {
  const [closed, setClosed] = useState('all')
  const [data, setData] = useState<SummaryData>()
  const filters = () => new URLSearchParams({profile: code, closed})
  useEffect(() => { fetch(async () => setData(await api<SummaryData>(root + '/part1/summary?' + filters()))) }, [code, closed])

  async function exportCsv() {
    let text = '', rows = 0, cursor: string | null = null
    for (let i = 0; i < MAX_PAGES; i++) {
      const q = filters(); q.set('limit', '500'); if (cursor) q.set('cursor', cursor)
      const page: CsvPage = await api<CsvPage>(root + '/part1/export/queue?' + q)
      text += page.csv; rows += page.rows; cursor = page.next
      if (!cursor) break
    }
    if (cursor) throw Error('Выгрузка остановлена: слишком много страниц. Сузьте фильтр.')
    save(`axon-queue-${code}.csv`, text, 'text/csv;charset=utf-8')
    note(`Выгружено строк: ${rows}. Все страницы очереди с текущим фильтром.`)
  }
  async function exportJournal() {
    const records: unknown[] = []
    let cursor: string | null = null
    for (let i = 0; i < MAX_PAGES; i++) {
      const page: JournalPage = await api<JournalPage>(root + '/part1/journal?limit=200' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''))
      records.push(...page.records); cursor = page.next
      if (!cursor) break
    }
    if (cursor) throw Error('Выгрузка журнала остановлена: слишком много страниц.')
    save('axon-journal.json', JSON.stringify({exported_at: new Date().toISOString(), records}, null, 1), 'application/json')
    note(`Выгружено записей журнала: ${records.length}. Секреты и токены скрыты сервером.`)
  }

  return <section className="panel" aria-label="Сводка">
    <div className="spread"><h1>Сводка</h1>
      <div className="row"><button onClick={() => run(exportCsv)}>Скачать CSV очереди</button>
        {role === 'admin' && <button onClick={() => run(exportJournal)}>Скачать журнал JSON</button>}</div></div>
    <label>Закрытые<select value={closed} onChange={e => setClosed(e.target.value)}>
      <option value="all">Все</option><option value="0">Открытые</option><option value="1">Закрытые</option></select></label>
    <small>Числа считаются по тем же правилам и фильтрам, что и очередь «Заявки». {role === 'admin' ? 'Администратор видит всю организацию.' : 'Этапы, сроки и суммы — только по вашим заявкам.'}</small>
    {data && <>
      <p>Всего заявок в очереди: <b>{data.total}</b> · просрочено: <b className={data.overdue ? 'overdue' : undefined}>{data.overdue}</b></p>
      <table aria-label="По этапам сделки"><caption>По этапам сделки</caption><tbody>
        {data.by_stage.map(s => <tr key={s.stage ?? 'none'}><th scope="row">{s.title}</th><td>{s.count}</td></tr>)}
        {!data.by_stage.length && <tr><td>Заявок нет</td></tr>}</tbody></table>
      <table aria-label="По режимам"><caption>По режимам диалога</caption><tbody>
        {Object.entries(data.by_mode).map(([m, n]) => <tr key={m}><th scope="row">{modeName[m] ?? m}</th><td>{n}</td></tr>)}</tbody></table>
      <table aria-label="Суммы"><caption>Суммы</caption><tbody>
        <tr><th scope="row">Последние предложения ({data.money.offered.count})</th><td>{money(data.money.offered)}</td></tr>
        <tr><th scope="row">Подтверждено гостем ({data.money.confirmed.count})</th><td>{money(data.money.confirmed)}</td></tr>
        <tr><th scope="row">Бронь подтверждена ({data.money.booked?.count ?? 0})</th><td>поставщиком или сотрудником</td></tr></tbody></table>
      <small>Предложение — расчёт, выданный гостю. Подтверждённая — заявка, подачу которой сервер проверил так же, как в карточке («Подача подтверждена»).
        {data.money.confirmed.truncated ? ' Проверено только первые 1000 подтверждений.' : ''}
        {data.money.confirmed.unverifiable ? ` Не удалось проверить подачу: ${data.money.confirmed.unverifiable} — они не входят в подтверждённые.` : ''}</small>
      {data.workload && <table aria-label="Нагрузка"><caption>Нагрузка по сотрудникам</caption>
        <thead><tr><th scope="col">Сотрудник</th><th scope="col">Заявок</th><th scope="col">Открытых</th><th scope="col">Просрочено</th></tr></thead>
        <tbody>{data.workload.map(w => <tr key={w.member}><th scope="row">{w.name}</th><td>{w.cases}</td><td>{w.open}</td><td>{w.overdue}</td></tr>)}</tbody></table>}
    </>}
  </section>
}
