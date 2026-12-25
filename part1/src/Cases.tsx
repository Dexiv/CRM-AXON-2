import {useState, useRef, useEffect} from 'react'
import {focusSoon} from './focus'
import {api, ApiError, root, explain} from './api'
import type {User, Row, Deal, Chat, Option, Stage} from './api'
import {modeName, stageNames} from './shared'
import {contactLine} from './contacts'
import {CustomerCard} from './CustomerCard'
import {CaseLog, CaseSummary} from './CaseDetails'
import type {Form} from './caseCard'
import type {Props} from './shared'
import {CaseService} from './CaseService'
import {Notifications} from './Notifications'
import {Transfer} from './Transfer'
import {dueLabel} from './serviceRecords'
import {StaffIntake} from './StaffIntake'
import {IntakeRecord} from './IntakeRecord'
import {BookingPanel, UnresolvedBookings} from './BookingPanel'
import {AftercarePanel, GuestRequests} from './AftercarePanel'
import type {Lifecycle} from './aftercareRules'

type QueueRow = Row & {stage_title: string | null, next: string, closed_at: string | null, cases_in_chat: number, due_at?: string | null, overdue?: boolean | null,
  /** AXON 0.77 sales queue: a submitted request without an owner that a staff member may take. */
  sale?: boolean, lifecycle?: Lifecycle | null, replaces?: number | null, replaced_by?: number | null, booking_blocked?: boolean | null}
type Page = {cases: QueueRow[], next: string | null, stages?: Stage[]}
type Selected = {row: QueueRow, chat: Chat, deal: Deal, form?: Form}

/** initialCase: «Открыть карточку» from «Диалоги» opens this case once the screen is mounted; consumed clears the request. */
export function Cases({code, run, fetch = run, user, note, initialCase, consumed}: Props & {user: User, note: (s: string) => void,
  initialCase?: string, consumed?: () => void}) {
  const [rows, setRows] = useState<QueueRow[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [stages, setStages] = useState<Stage[]>([])
  const [known, setKnown] = useState<number[]>([])
  const [version, setVersion] = useState('')
  const [mode, setMode] = useState('')
  const [closed, setClosed] = useState('all')
  const [view, setView] = useState<'list' | 'board'>('list')
  const [selected, select] = useState<Selected>()
  const [reason, why] = useState('')
  const [reply, text] = useState('')
  const [intent, choose] = useState<Option>()
  const [draft, type] = useState('')
  const [search, setSearch] = useState('')
  const [customer, showCustomer] = useState<string>()
  const [loaded, setLoaded] = useState(false)
  const [overdue, setOverdue] = useState(false)
  const [picked, pick] = useState<string[]>([])
  const [stamp, touch] = useState(0)
  const [creating, setCreating] = useState(false)
  const last = useRef<{body: string, id: string} | null>(null)
  const intentOpener = useRef<HTMLButtonElement | null>(null)
  const createOpener = useRef<HTMLButtonElement>(null)
  const cardRef = useRef<HTMLElement>(null)

  function query(after?: string) {
    const p = new URLSearchParams({profile: code, closed, limit: '50'})
    if (version) p.set('version', version)
    if (mode) p.set('mode', mode)
    if (search) p.set('q', search)
    if (overdue) p.set('overdue', '1')
    if (after) p.set('cursor', after)
    return root + '/part1/queue?' + p
  }
  function remember(list: QueueRow[]) {
    setKnown(k => [...new Set([...k, ...list.map(r => r.version)])].sort((a, b) => b - a))
  }
  async function fetchRows() {
    const page = await api<Page>(query())
    setRows(page.cases); setCursor(page.next); setStages(page.stages ?? []); remember(page.cases); setLoaded(true); touch(t => t + 1)
    return page.cases
  }
  async function load() { await fetchRows() }
  /** The card's own row read again (it may be beyond the loaded page or filtered out of the list). */
  async function rowById(id: string) {
    return (await api<Page>(root + '/part1/queue?' + new URLSearchParams({case: id, closed: 'all', limit: '1'}))).cases[0]
  }
  async function refreshCard(row: QueueRow) { await load(); await read((await rowById(row.id)) ?? row) }
  /** E01: after a staff intake the queue is reloaded and the new case opens in the card. */
  async function created(caseId: string) {
    setCreating(false)
    const row = (await fetchRows()).find(r => r.id === caseId)
    if (row) await read(row)
  }
  function closeIntent() { choose(undefined); why(''); focusSoon(() => intentOpener.current) }
  async function more() {
    if (!cursor) return
    const page = await api<Page>(query(cursor))
    setRows(r => [...r, ...page.cases]); setCursor(page.next); remember(page.cases)
  }
  useEffect(() => { fetch(load) }, [code, version, mode, closed, search, overdue])
  useEffect(() => { if (!version) setView('list') }, [version])
  useEffect(() => {
    if (!initialCase) return
    consumed?.()
    fetch(async () => {
      const row = await rowById(initialCase)
      if (!row) throw Error('Заявка вам недоступна: её передали другому сотруднику или доступ изменился.')
      await read(row)
      focusSoon(() => cardRef.current)
    })
  }, [])
  // Keyboard users land in the confirmation, where Escape cancels it and returns to the chosen transition.
  useEffect(() => { if (intent) focusSoon(() => document.querySelector<HTMLElement>('form[aria-label="Подтверждение перехода"] :is(textarea, button)')) }, [intent])

  async function read(row: QueueRow): Promise<Deal> {
    const chat = await api<Chat>(root + '/chats/' + row.chat_id + '?case_id=' + row.id)
    const deal = await api<Deal>(root + '/cases/' + row.id + '/deal')
    if (deal.enabled && deal.case_revision !== chat.revision) throw Error('Данные изменились при открытии. Обновите карточку.')
    const form = await api<Form>(root + '/part1/chats/' + row.chat_id + '/form')
    select({row, chat, deal, form}); choose(undefined); showCustomer(c => c === chat.customer ? c : undefined)
    return deal
  }
  /** move: a deal transition; whole: a command about the whole dialogue, sent without case_id. */
  async function command(row: QueueRow, body: object, move = false, whole = false) {
    const key = JSON.stringify([row.id, body])
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    const url = move ? '/cases/' + row.id + '/deal' : '/chats/' + row.chat_id
    try {
      await api(root + url, {...body, ...(move || whole ? {} : {case_id: row.id}), event_id: last.current.id})
    } catch (e) {
      // A stale decision: show the new state and ask for a new decision with a new key.
      if (e instanceof ApiError && (e.code === 'stale_revision' || e.code === 'stale_owner')) {
        last.current = null; why(''); choose(undefined)
        await load(); await read(row)
        throw Error(e.message + ' Карточка обновлена — проверьте новое состояние.')
      }
      throw e
    }
    last.current = null; why(''); text(''); choose(undefined)
    note(move ? 'Этап изменён. Решение записано в историю.' : 'Действие выполнено.')
    await load()
    await read(row)
  }
  /** A drop only expresses an intent: the server decides whether that transition is allowed. */
  function dropOn(id: string, stage: string) {
    const row = rows.find(r => r.id === id)
    if (!row || row.deal_stage === stage) return
    run(async () => {
      const deal = await read(row)
      const option = deal.available.find(o => o.to === stage)
      if (option) { choose(option); why(''); return }
      const refused = deal.unavailable.find(o => o.to === stage)
      throw Error(refused ? refused.title + ': ' + (explain[refused.blocked_by!] ?? 'переход недоступен.') : 'Из текущего этапа в эту колонку перехода нет.')
    })
  }
  function openToMove(row: QueueRow) {
    run(async () => {
      await read(row)
      focusSoon(() => document.querySelector<HTMLElement>('.transitions button'))
    })
  }

  const data = rows
  // E05: an administrator hands over any conversation with an owner; an employee only their own.
  const movable = (r: QueueRow) => r.mode === 'human' && !r.closed_at && (user.role === 'admin' || r.assignee === user.member)
  const contact = selected && contactLine(selected.chat.contacts, selected.chat.contact_source)
  // Decision 2 of the 0.77 plan: after an approved cancellation the card offers «Отказ»; the server never closes the deal itself.
  const lostOption = selected?.deal.enabled ? selected.deal.available.find(o => o.kind === 'lost') : undefined
  const take = (r: QueueRow) => <button className="primary" onClick={() => run(() => command(r, {action: 'take'}))}>Взять диалог</button>
  /** The server decides: a request that left the sales queue meanwhile (taken by someone else, changed or cancelled
   *  by the guest, a person called, the chat closed) is refused, so the queue is reloaded and says why it may be. */
  async function takeRequest(r: QueueRow) {
    try { await command(r, {action: 'take_request'}) } catch (e) {
      if (e instanceof ApiError && (e.code === 'not_found' || e.code === 'request_not_available')) {
        await load()
        throw Error('Заявка больше не ждёт сотрудника: её взял другой сотрудник, гость её меняет или разговор закрыт. Очередь обновлена.')
      }
      throw e
    }
    note('Заявка закреплена за вами: ассистент остановлен, отвечаете вы.')
  }
  const takeSale = (r: QueueRow) => <button className="primary" onClick={() => run(() => takeRequest(r))}>Взять заявку</button>
  const card = (r: QueueRow) => <div className="line" key={r.id} draggable={view === 'board'}
    onDragStart={e => e.dataTransfer.setData('text/plain', r.id)}>
    <div><b>{r.customer || 'Свободный диалог'}</b><small>{r.id.slice(0, 8)} · v{r.version} · {modeName[r.mode]}</small>
      <small>{r.stage_title ?? ''}{r.deal_review ? ' · Нужен пересмотр' : ''}</small>
      <small className="next">Дальше: {r.next}</small>
      {r.cases_in_chat > 1 && <small>Заявок в разговоре: {r.cases_in_chat}</small>}
      {r.due_at && <small className={r.overdue ? 'overdue' : undefined}>{dueLabel(r.due_at, !!r.overdue)}</small>}
      {movable(r) && <label className="inline row"><input type="checkbox" checked={picked.includes(r.chat_id)}
        onChange={() => pick(list => list.includes(r.chat_id) ? list.filter(c => c !== r.chat_id) : [...list, r.chat_id])}/>Передать разговор</label>}</div>
    {r.sale && !r.assignee && user.role === 'employee' ? takeSale(r)
      : r.mode === 'waiting' && user.role === 'employee' && !r.assignee ? take(r)
      : view === 'board' ? <button onClick={() => openToMove(r)}>Открыть и перевести</button>
      : <button aria-pressed={selected?.row.id === r.id} onClick={() => run(async () => { why(''); text(''); await read(r) })}>Открыть</button>}
  </div>

  return <><div className="spread"><h1>Заявки</h1>
    <div className="row">
      {version && <div className="row" role="group" aria-label="Вид очереди">
        <button aria-pressed={view === 'list'} onClick={() => setView('list')}>Список</button>
        <button aria-pressed={view === 'board'} onClick={() => setView('board')}>Доска</button></div>}
      <button ref={createOpener} aria-expanded={creating} onClick={() => setCreating(c => !c)}>Новое обращение</button>
      <button onClick={() => run(async () => { await load(); if (selected) await read(selected.row) })}>Обновить</button></div></div>
    {creating && <StaffIntake code={code} run={run} fetch={fetch} note={note} done={created}
      close={() => { setCreating(false); focusSoon(() => createOpener.current) }}/>}
    <div className="row">
      <label>Версия<select value={version} onChange={e => setVersion(e.target.value)}>
        <option value="">Все версии</option>{known.map(v => <option key={v} value={v}>v{v}</option>)}</select></label>
      <label>Режим<select value={mode} onChange={e => setMode(e.target.value)}>
        <option value="">Любой</option><option value="waiting">Ждёт сотрудника</option><option value="human">У сотрудника</option>
        <option value="auto">Автоматически</option></select></label>
      <label>Закрытые<select value={closed} onChange={e => setClosed(e.target.value)}>
        <option value="all">Все</option><option value="0">Открытые</option><option value="1">Закрытые</option></select></label>
    </div>
    <Notifications fetch={fetch} stamp={String(stamp)} overdueOnly={overdue} toggleOverdue={() => setOverdue(o => !o)}/>
    {user.role === 'admin' && <UnresolvedBookings fetch={fetch} stamp={stamp}/>}
    {user.role === 'admin' && <GuestRequests fetch={fetch} stamp={stamp}/>}
    {picked.length > 0 && <Transfer chats={picked} me={user.member} run={run} fetch={fetch} note={note} clear={() => pick([])}
      done={async () => { await load(); if (selected) await read(selected.row).catch(() => select(undefined)) }}/>}
    <p>Подпись этапа берётся из версии разговора. Взятие диалога назначает вам все его заявки, этап каждой меняется отдельно.</p>
    {view === 'board' ? <div className="board">{stages.map(s =>
      <section key={s.id} className="panel column" aria-label={'Колонка ' + s.title}
        onDragOver={e => e.preventDefault()} onDrop={e => { e.preventDefault(); dropOn(e.dataTransfer.getData('text/plain'), s.id) }}>
        <h3>{s.title}</h3>{data.filter(r => r.deal_stage === s.id).map(card)}
      </section>)}</div> : null}
    {view === 'board' && search && <div className="row"><small>Доска показывает результаты поиска «{search}».</small><button onClick={() => { type(''); setSearch('') }}>Сбросить поиск</button></div>}
    {view === 'board' && cursor && <button onClick={() => run(more)}>Показать ещё</button>}
    <div className="columns">
      {view === 'list' && <section className="panel" aria-label="Очередь">
        <form className="row" onSubmit={e => { e.preventDefault(); setSearch(draft.trim()) }}>
          <input aria-label="Поиск по клиентам и контактам" placeholder="Имя клиента или контакт" maxLength={100} value={draft} onChange={e => type(e.target.value)}/>
          <button>Найти</button>{search && <button type="button" onClick={() => { type(''); setSearch('') }}>Сбросить</button>}</form>
        {loaded && !data.length && <p>{search ? 'Совпадений нет. Сбросьте поиск.' : overdue ? 'Просроченных заявок нет.' : 'Пока нет доступных обращений. Для создания пройдите путь гостя под администратором.'}</p>}
        {data.map(card)}
        {cursor && <button onClick={() => run(more)}>Показать ещё</button>}
      </section>}
      {selected ? <article className="panel" ref={cardRef} tabIndex={-1} aria-label="Карточка заявки">
        <div className="spread"><h2>{selected.deal.title || 'Без воронки'}</h2><small>v{selected.row.version} · {selected.row.id.slice(0, 8)}</small></div>
        {rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).length > 0 && <div className="row">
          <small>Другие заявки этого разговора:</small>
          {rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).map(r =>
            <button key={r.id} onClick={() => run(async () => { await read(r) })}>№ {r.case_number} · {r.stage_title ?? 'без этапа'}</button>)}</div>}
        {search && selected.row.cases_in_chat > 1 + rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).length &&
          <small>Часть заявок этого разговора скрыта поиском. Сбросьте поиск, чтобы увидеть все.</small>}
        {selected.chat.mode === 'waiting' && take(selected.row)}
        {user.role === 'admin' && selected.chat.owner_unavailable && <div className="confirm" role="alert">
          <b>Владелец недоступен</b>
          <small>Сотрудник, у которого этот диалог, отключён. Заберите диалог себе, чтобы гость не остался без ответа.
            Сервер проверит, что владелец за это время не сменился.</small>
          <button className="primary" onClick={() => run(async () => {
            await command(selected.row, {action: 'recover_owner', expected_owner: selected.chat.owner, expected_epoch: selected.chat.owner_epoch}, false, true)
            note('Диалог теперь у вас.')
          })}>Забрать диалог себе</button></div>}
        {contact && <div className="line">{contact.label}<b>{contact.value}</b></div>}
        {selected.chat.customer && <button onClick={() => showCustomer(selected.chat.customer)}>Карточка клиента</button>}
        {customer && <CustomerCard id={customer} stamp={[selected.chat.revision, selected.chat.mode, selected.deal.revision].join(':')}
          fetch={fetch} run={run} close={() => showCustomer(undefined)}
          open={async row => { showCustomer(undefined); why(''); text(''); await read(row) }}/>}
        <CaseSummary chat={selected.chat} deal={selected.deal} form={selected.form} version={selected.row.version} me={user.member} role={user.role}/>
        <BookingPanel key={'booking-' + selected.row.id} caseId={selected.row.id} admin={user.role === 'admin'} run={run} fetch={fetch} note={note}
          stamp={[selected.chat.revision, selected.deal.revision, stamp].join(':')} changed={() => refreshCard(selected.row)}
          blocked={!!selected.row.booking_blocked}/>
        <AftercarePanel key={'aftercare-' + selected.row.id} row={selected.row} admin={user.role === 'admin'}
          run={run} fetch={fetch} note={note} stamp={[selected.chat.revision, selected.deal.revision, stamp].join(':')}
          changed={() => refreshCard(selected.row)}
          offerLost={lostOption ? () => { intentOpener.current = null; choose(lostOption); why('Гость отменил заявку после подачи (отмена одобрена)') } : null}/>
        <IntakeRecord key={'intake-' + selected.row.id} caseId={selected.row.id} run={run} fetch={fetch} note={note}/>
        {selected.deal.enabled && <>
          <h3>Куда можно перевести</h3>
          <div className="row transitions">{selected.deal.available.map(x => <button key={x.to} aria-pressed={intent?.to === x.to} onClick={e => { intentOpener.current = e.currentTarget; choose(x); why('') }}>{x.title}</button>)}</div>
          {!selected.deal.available.length && <small>Для вашей роли нет доступного перехода.</small>}
          {selected.deal.unavailable.map(x => <small key={x.to}>{x.title} · {explain[x.blocked_by!]}</small>)}
          {intent && <form className="confirm" aria-label="Подтверждение перехода" onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); closeIntent() } }}
            onSubmit={e => { e.preventDefault(); run(() => command(selected.row, {to: intent.to, expected_revision: selected.deal.revision, expected_case_revision: selected.deal.case_revision, ...(intent.reason_required ? {reason: reason.trim()} : {})}, true)) }}>
            <b>{selected.deal.title} → {intent.title}</b><small>Escape — отменить переход.</small>
            {intent.reason_required && <label>Причина<textarea required maxLength={500} value={reason} onChange={e => why(e.target.value)}/></label>}
            <button className="primary" disabled={intent.reason_required && !reason.trim()}>Подтвердить переход</button></form>}
          <details><summary>История переходов · {selected.deal.history.length}</summary>{selected.deal.history.map(h => <p key={h.revision}>{stages.find(x => x.id === h.source)?.title ?? stageNames[h.source] ?? h.source} → {stages.find(x => x.id === h.target)?.title ?? stageNames[h.target] ?? h.target} {h.reason}</p>)}</details></>}
        <CaseService caseId={selected.row.id} run={run} fetch={fetch} note={note} changed={load}/>
        <CaseLog chat={selected.chat} form={selected.form}/>
        {selected.chat.mode === 'human' && selected.chat.owner === user.member && !selected.chat.closed_at && <form className="row" onSubmit={e => { e.preventDefault(); run(() => command(selected.row, {action: 'reply', text: reply.trim()})) }}>
          <input aria-label="Ответ гостю" placeholder="Ответ гостю" required value={reply} onChange={e => text(e.target.value)}/><button disabled={!reply.trim()}>Ответить</button></form>}
      </article> : view === 'list' && <div className="placeholder">Выберите обращение в очереди</div>}
    </div></>
}
