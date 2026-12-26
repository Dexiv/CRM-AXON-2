import {t as uiText,formatLocale as uiFormatLocale,useLocale} from './i18n/locale'
import type {Preset} from './operations/queue'
import {summaryText} from './operations/summaryLabels'
import './operations/summaryActions.css'
import {useEffect, useState} from 'react'
import './operations/operations.css'
import {api, root} from './api'
import type {Role, SummaryData, Totals} from './api'
import {modeName} from './shared'
import {RoomNightAnalytics} from './availability/RoomNightAnalytics'
import {OperationsStatus} from './operations/OperationsStatus'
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

const money = (t: Totals) => Object.entries(t.totals).map(([c, v]) => v + ' ' + c).join(', ') || '—'

type Action='takeover'|'sales'|'review'|'late'
type ExtendedSummary=SummaryData & {scope:{visible:number,details:number,active_details:number},actions:Record<Action,number>,stage_groups:{profile:string;version:number;stage:string|null;title:string|null;count:number}[],checked_at:string,source:'crm_ledger',actual_revenue:null,money:SummaryData['money'] & {confirmed:Totals & {verification_limit:number,checked_count:number}}}

/** E06: numbers of the queue under the same filters and access rules, CSV of every page, JSON journal for the administrator. */
export function Summary({code, run, fetch = run, role, note, openQueue}: Props & {role: Role, note: (s: string) => void,openQueue?: (preset:Preset["id"])=>void}) {
  const locale=useLocale(), tr=(key:Parameters<typeof summaryText>[0])=>summaryText(key,locale)
  const [closed, setClosed] = useState('all')
  const [data, setData] = useState<ExtendedSummary>()
  const filters = () => new URLSearchParams({profile: code, closed})
  const [refresh, setRefresh] = useState(0)
  const [requestState, setRequestState] = useState<'loading' | 'ready' | 'error'>('loading')
  useEffect(() => {
    let active = true
    setData(undefined); setRequestState('loading')
    fetch(async () => {
      try {
        const result = await api<ExtendedSummary>(root + '/part1/summary?' + filters())
        if (active) { setData(result); setRequestState('ready') }
      } catch (error) {
        if (active) { setRequestState('error'); throw error }
      }
    })
    return () => { active = false }
  }, [code, closed, refresh])

  async function exportCsv() {
    let text = '', rows = 0, cursor: string | null = null
    for (let i = 0; i < MAX_PAGES; i++) {
      const q = filters(); q.set('limit', '500'); if (cursor) q.set('cursor', cursor)
      const page: CsvPage = await api<CsvPage>(root + '/part1/export/queue?' + q)
      text += page.csv; rows += page.rows; cursor = page.next
      if (!cursor) break
    }
    if (cursor) throw Error(uiText("Выгрузка остановлена: слишком много страниц. Сузьте фильтр."))
    save(`axon-queue-${code}.csv`, text, 'text/csv;charset=utf-8')
    note(`${uiText("Выгружено строк: ")}${rows}${uiText(". Все страницы очереди с текущим фильтром.")}`)
  }
  async function exportJournal() {
    const records: unknown[] = []
    let cursor: string | null = null
    for (let i = 0; i < MAX_PAGES; i++) {
      const page: JournalPage = await api<JournalPage>(root + '/part1/journal?limit=200' + (cursor ? '&cursor=' + encodeURIComponent(cursor) : ''))
      records.push(...page.records); cursor = page.next
      if (!cursor) break
    }
    if (cursor) throw Error(uiText("Выгрузка журнала остановлена: слишком много страниц."))
    save('axon-journal.json', JSON.stringify({exported_at: new Date().toISOString(), records}, null, 1), 'application/json')
    note(`${uiText("Выгружено записей журнала: ")}${records.length}. ${tr("journalNote")}`)
  }

  const stages=data?.stage_groups??[]
  const stageSum = stages.reduce((sum, x) => sum + x.count, 0)
  const stamps = data?.scope ? [
    {label: role==='admin'?uiText("Всего заявок"):tr('visible'), value: data.scope.visible, hint: tr('selectedFilter')},
    ...(role==='admin'?[]:[{label: tr('detail'), value: data.scope.details, hint: tr('own')}]),
    {label: tr('active'), value: data.scope.active_details, hint: tr('activeHint')},
    {label: uiText("Просрочено"), value: data.overdue, hint: tr('selectedFilter'), warn: data.overdue > 0},
  ] : []
  const actions: {id:Action,title:Parameters<typeof summaryText>[0],hint:Parameters<typeof summaryText>[0]}[]=[
    {id:'takeover',title:'takeover',hint:'takeoverHint'},
    {id:'sales',title:'sales',hint:'salesHint'},
    {id:'review',title:'review',hint:'reviewHint'},
    {id:'late',title:'late',hint:'lateHint'},
  ]
  return <section className="ops-screen ops-report" aria-label={uiText("Сводка")}>
    <div className="spread ops-heading"><div><span className="ops-kicker">{uiText("Рабочие показатели")}</span><h1>{uiText("Сводка")}</h1>
      <p>{uiText("Состояние очереди, этапы сделок и нагрузка команды.")}</p></div>
      <div className="row"><button onClick={() => run(exportCsv)}>{uiText("Скачать CSV очереди")}</button>
        {role === 'admin' && <button onClick={() => run(exportJournal)}>{uiText("Скачать журнал JSON")}</button>}</div></div>
    {data?.actions&&<section className="summary-actions panel" aria-labelledby="summary-action-title">
      <header><h2 id="summary-action-title">{tr('actionTitle')}</h2><small>{tr('actionScope')}</small></header>
      <div className="summary-action-grid">{actions.map(item=><button key={item.id} type="button" className={'summary-action'+(data.actions[item.id]?' summary-action--attention':'')}
        data-summary-preset={item.id} disabled={!openQueue} onClick={()=>openQueue?.(item.id)}>
        <span><strong>{tr(item.title)}</strong><small>{tr(item.hint)}</small></span><b data-action-count={item.id}>{data.actions[item.id].toLocaleString(uiFormatLocale())}</b><span aria-hidden="true">↗</span></button>)}</div>
      <p>{tr('actionHint')}</p>
    </section>}
    <div className="ops-report-filter"><label>{uiText("Закрытые")}<select value={closed} onChange={e => setClosed(e.target.value)}>
      <option value="all">{uiText("Все")}</option><option value="0">{uiText("Открытые")}</option><option value="1">{uiText("Закрытые")}</option></select></label>
      <small>{uiText("Сводка и CSV учитывают выбранный профиль и тот же фильтр, что и очередь. ")}{role === 'admin' ? uiText("Видны данные всей организации.") : uiText("Этапы, сроки и суммы видны только по вашим заявкам.")}</small>
      <button type="button" onClick={() => setRefresh(n => n + 1)}>{uiText("Обновить сводку")}</button></div>
    {requestState === 'loading' && <div className="ops-empty" aria-live="polite">{uiText("Загружаем показатели…")}</div>}
    {requestState === 'error' && <div className="ops-empty"><strong>{uiText("Сводку не удалось загрузить")}</strong><p>{uiText("Нажмите «Обновить сводку», чтобы повторить запрос.")}</p></div>}
    {data && <>
      <div className="summary-evidence"><small>{tr('evidence')}{data.checked_at&&Number.isFinite(Date.parse(data.checked_at))?' · '+new Date(data.checked_at).toLocaleString(uiFormatLocale(),{timeZone:'Asia/Bishkek',dateStyle:'short',timeStyle:'short'})+' (Asia/Bishkek)':''}</small></div>
      <div className="ops-stats" data-cards={stamps.length}>{stamps.map(s => <div className={'ops-stat' + (s.warn ? ' ops-stat--warn' : '')} key={s.label}>
        <small>{s.label}</small><strong>{s.value.toLocaleString(uiFormatLocale())}</strong><span>{s.hint}</span></div>)}</div>
      <div className="ops-report-grid">
      <section className="panel"><table aria-label={uiText("По этапам сделки")}><caption>{uiText("По этапам сделки")}</caption><tbody>
        {stages.map(s => <tr key={s.profile+'|'+s.version+'|'+(s.stage??'none')}><th scope="row">{s.title??tr('stageUnknown')} <small className="summary-version">v{s.version}</small></th><td><span className="ops-stage-scale" aria-hidden="true"><span style={{width: (stageSum ? s.count / stageSum * 100 : 0) + '%'}}/></span>{s.count}</td></tr>)}
        {!stages.length && <tr><td colSpan={2}>{uiText("Заявок нет")}</td></tr>}</tbody></table></section>
      <section className="panel"><table aria-label={uiText("По режимам")}><caption>{tr('modeCases')}</caption><tbody>
        {Object.entries(data.by_mode).map(([m, n]) => <tr key={m}><th scope="row">{modeName[m] ?? m}</th><td>{n}</td></tr>)}
        {!Object.keys(data.by_mode).length && <tr><td colSpan={2}>{uiText("Диалогов нет")}</td></tr>}</tbody></table></section>
      </div>
      <section className="panel">
      <table aria-label={uiText("Суммы")}><caption>{uiText("Суммы")}</caption><tbody>
        <tr><th scope="row">{uiText("Последние предложения (")}{data.money.offered.count})</th><td>{money(data.money.offered)}</td></tr>
        <tr><th scope="row">{uiText("Подтверждено гостем (")}{data.money.confirmed.count}){data.money.confirmed.truncated?' · '+tr('partial'):''}</th><td>{money(data.money.confirmed)}</td></tr>
        <tr><th scope="row">{tr('bookingHistory')} ({data.money.booked?.count ?? 0})</th><td>{tr('bookingSource')}</td></tr>
        <tr><th scope="row">{tr('revenue')}</th><td>{tr('unknown')}</td></tr></tbody></table>
      <div className="summary-money-note"><small>{tr('moneyMeaning')}</small>
        {data.money.confirmed.truncated&&<small className="summary-partial">{tr('checkedLimit')}: {data.money.confirmed.verification_limit??'—'}. {tr('partial')}</small>}
        {!!data.money.confirmed.unverifiable&&<small className="summary-partial">{uiText(" Не удалось проверить подачу: ")}{data.money.confirmed.unverifiable}{uiText(" — они не входят в подтверждённые.")}</small>}</div></section>
      {data.workload && <section className="panel ops-table-scroll"><table aria-label={uiText("Нагрузка")}><caption>{uiText("Нагрузка по сотрудникам")}</caption>
        <thead><tr><th scope="col">{uiText("Сотрудник")}</th><th scope="col">{uiText("Заявок")}</th><th scope="col">{uiText("Открытых")}</th><th scope="col">{uiText("Просрочено")}</th></tr></thead>
        <tbody>{data.workload.map(w => <tr key={w.member}><th scope="row">{w.name}</th><td>{w.cases}</td><td>{w.open}</td><td>{w.overdue}</td></tr>)}
        {!data.workload.length && <tr><td colSpan={4}>{uiText("Нет данных о нагрузке")}</td></tr>}</tbody></table><small>{tr('workloadHint')}</small></section>}
    </>}
    {code === 'hotel' && <RoomNightAnalytics/>}
    {role==='admin'&&<OperationsStatus/>}
  </section>
}
