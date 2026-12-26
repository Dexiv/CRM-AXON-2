import {t as uiText} from './i18n/locale'
import {useState, useRef, useEffect} from 'react'
import {appendPage, applyPreset, boardGroups, clearFilters, matchesPreset, presets, queueParams} from './operations/queue'
import type {QueueFilters,Attention,Preset} from './operations/queue'
import {workLabel,w} from './operations/workbench'
import type {Work} from './operations/workbench'
import {OperatorNext} from './OperatorNext'
import './operations/operations.css'
import {focusSoon} from './focus'
import {api, ApiError, root, explain} from './api'
import type {User, Row, Deal, Chat, Option, Stage} from './api'
import {modeName, stageNames} from './shared'
import {contactLine} from './contacts'
import {CustomerCard} from './CustomerCard'
import {CaseLog, CaseSummary} from './CaseDetails'
import {CaseHandoffContext} from './HandoffContext'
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

type QueueRow = Row & {profile?:string,openable?:boolean,work?:Work,origin_id?:string|null,replacement_id?:string|null,stage_title: string | null, next: string, closed_at: string | null, cases_in_chat: number, due_at?: string | null, overdue?: boolean | null,
  /** AXON 0.77 sales queue: a submitted request without an owner that a staff member may take. */
  sale?: boolean, lifecycle?: Lifecycle | null, replaces?: number | null, replaced_by?: number | null, booking_blocked?: boolean | null}
type Page = {cases: QueueRow[], next: string | null, stages?: Stage[]}
type Selected = {row: QueueRow, chat: Chat, deal: Deal, form?: Form}

/** initialCase: «Открыть карточку» from «Диалоги» opens this case once the screen is mounted; consumed clears the request. */
export function Cases({code, run, fetch = run, user, note, initialCase, consumed, initialPreset, presetConsumed, openDialogue, navigateCase}: Props & {user: User, note: (s: string) => void,
  initialCase?: string, consumed?: () => void, initialPreset?:Preset['id'],presetConsumed?:()=>void,
  openDialogue?:(chatId:string,profile?:string)=>void,navigateCase?:(id:string,profile?:string)=>void}) {
  const [rows, setRows] = useState<QueueRow[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [stages, setStages] = useState<Stage[]>([])
  const [known, setKnown] = useState<number[]>([])
  const startPreset=presets.find(p=>p.id===initialPreset)??presets[0]
  const [version, setVersion] = useState('')
  const [mode, setMode] = useState<string>(startPreset.mode)
  const [closed, setClosed] = useState<string>(startPreset.closed)
  const [attention,setAttention]=useState<Attention>(startPreset.attention)
  const [view, setView] = useState<'list' | 'board'>('list')
  const [selected, select] = useState<Selected>()
  const [reason, why] = useState('')
  const [reply, text] = useState('')
  const [intent, choose] = useState<Option>()
  const [draft, type] = useState('')
  const [search, setSearch] = useState('')
  const [customer, showCustomer] = useState<string>()
  const [loadState, setLoadState] = useState<'loading' | 'ready' | 'error'>('loading')
  const loadTicket = useRef(0)
  const readTicket=useRef(0)
  const [overdue, setOverdue] = useState<boolean>(startPreset.overdue)
  const [picked, pick] = useState<string[]>([])
  const [stamp, touch] = useState(0)
  const [creating, setCreating] = useState(false)
  const last = useRef<{body: string, id: string} | null>(null)
  const intentOpener = useRef<HTMLButtonElement | null>(null)
  const createOpener = useRef<HTMLButtonElement>(null)
  const cardRef = useRef<HTMLElement>(null)
  const caseOpener = useRef<HTMLButtonElement | null>(null)
  const listHeading = useRef<HTMLHeadingElement>(null)

  const filters: QueueFilters = {version, mode, closed, search, overdue,attention}
  const hasFilters = !!(search || version || mode || closed !== 'all' || overdue || attention)
  function updateFilters(next: QueueFilters) {
    setVersion(next.version); setMode(next.mode); setClosed(next.closed)
    setSearch(next.search); setOverdue(next.overdue);setAttention(next.attention??'')
  }
  function resetFilters() { type(''); updateFilters(clearFilters) }
  function query(after?: string) { return root + '/part1/queue?' + queueParams(code, filters, after) }
  function remember(list: QueueRow[]) {
    setKnown(k => [...new Set([...k, ...list.map(r => r.version)])].sort((a, b) => b - a))
  }
  async function fetchRows() {
    const ticket = ++loadTicket.current
    setLoadState('loading')
    try {
      const page = await api<Page>(query())
      if (ticket !== loadTicket.current) return []
      setRows(page.cases); setCursor(page.next); setStages(page.stages ?? []); remember(page.cases)
      setLoadState('ready'); touch(t => t + 1)
      return page.cases
    } catch (error) {
      if (ticket !== loadTicket.current) return []
      setLoadState('error')
      if(error instanceof ApiError&&['denied','not_found'].includes(error.code)){setRows([]);setCursor(null);select(undefined);showCustomer(undefined);readTicket.current++}
      throw error
    }
  }
  async function load() { await fetchRows() }
  /** The card's own row read again (it may be beyond the loaded page or filtered out of the list). */
  async function rowById(id: string) {
    return (await api<Page>(root + '/part1/queue?' + new URLSearchParams({case: id, closed: 'all', limit: '1'}))).cases[0]
  }
  async function refreshCard(row:QueueRow) { await load(); await read(row) }
  /** Exact scoped links work beyond the visible page, or switch the selected profile first. */
  async function linked(id:string){
    const row=await rowById(id)
    if(!row)throw Error(w('cardUnavailable'))
    if(row.profile&&row.profile!==code){
      if(!navigateCase)throw Error(w('profileBlocked'))
      navigateCase(id,row.profile);return
    }
    if(!row.openable&&row.openable!==undefined){
      if(row.work?.code==='takeover'||row.work?.code==='sales'){openDialogue?.(row.chat_id,row.profile);return}
      throw Error(w('cardUnavailable'))
    }
    await read(row);focusSoon(()=>cardRef.current)
  }
  /** E01: after a staff intake the queue is reloaded and the new case opens in the card. */
  async function created(caseId: string) {
    setCreating(false)
    const row = (await fetchRows()).find(r => r.id === caseId) ?? await rowById(caseId)
    if (row) await read(row)
  }
  function closeIntent() { choose(undefined); why(''); focusSoon(() => intentOpener.current) }
  async function more() {
    if (!cursor || loadState !== 'ready') return
    const ticket = loadTicket.current
    const page = await api<Page>(query(cursor))
    if (ticket !== loadTicket.current) return
    setRows(r => appendPage(r, page.cases)); setCursor(page.next); remember(page.cases)
  }
  useEffect(() => {
    pick([]); setRows([]); setCursor(null); setStages([])
    fetch(load)
    return () => { loadTicket.current++ }
  }, [code, version, mode, closed, search, overdue,attention])
  useEffect(()=>{if(!initialPreset)return;const p=presets.find(p=>p.id===initialPreset);if(p){type('');updateFilters(applyPreset(clearFilters,p));setView('list')}presetConsumed?.()},[initialPreset])
  useEffect(() => { if (!version) setView('list') }, [version])
  useEffect(() => {
    if (!initialCase) return
    consumed?.()
    fetch(async () => {
      await linked(initialCase)
    })
  }, [initialCase])
  // Keyboard users land in the confirmation, where Escape cancels it and returns to the chosen transition.
  useEffect(() => { if (intent) focusSoon(() => document.querySelector<HTMLElement>('form[data-transition-confirm] :is(textarea, button)')) }, [intent])

  async function read(row: QueueRow): Promise<Deal> {
    const ticket=++readTicket.current
    try{
      const fresh=await rowById(row.id)
      if(!fresh||fresh.openable===false)throw new ApiError('not_found')
      if(fresh.profile&&fresh.profile!==code)throw Error(w('profileBlocked'))
      const chat=await api<Chat>(root+'/chats/'+fresh.chat_id+'?case_id='+fresh.id)
      const deal=await api<Deal>(root+'/cases/'+fresh.id+'/deal')
      if(deal.enabled&&deal.case_revision!==chat.revision)throw Error(uiText("Данные изменились при открытии. Обновите карточку."))
      const form=await api<Form>(root+'/part1/chats/'+fresh.chat_id+'/form')
      if(ticket!==readTicket.current)throw Error(w('cardUnavailable'))
      select({row:fresh,chat,deal,form});choose(undefined);showCustomer(c=>c===chat.customer?c:undefined)
      return deal
    }catch(e){
      if(ticket===readTicket.current&&e instanceof ApiError&&['denied','not_found'].includes(e.code)){
        select(undefined);showCustomer(undefined);choose(undefined);text('');why('')
      }
      throw e
    }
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
        throw Error(e.message + uiText(" Карточка обновлена — проверьте новое состояние."))
      }
      if(e instanceof ApiError&&['denied','not_found','request_not_available','not_waiting'].includes(e.code)){
        last.current=null;select(undefined);showCustomer(undefined);choose(undefined);text('');why('');await load()
      }
      throw e
    }
    last.current = null; why(''); text(''); choose(undefined)
    note(move ? uiText("Этап изменён. Решение записано в историю.") : uiText("Действие выполнено."))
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
      throw Error(refused ? refused.title + ': ' + (explain[refused.blocked_by!] ?? uiText("переход недоступен.")) : uiText("Из текущего этапа в эту колонку перехода нет."))
    })
  }
  function openToMove(row: QueueRow) {
    run(async () => {
      await read(row)
      focusSoon(() => document.querySelector<HTMLElement>('.transitions button'))
    })
  }

  function openCase(row: QueueRow, opener: HTMLButtonElement) {
    caseOpener.current = opener
    run(async () => { why(''); text(''); await read(row); focusSoon(() => cardRef.current) })
  }
  function closeCard() {
    readTicket.current++;select(undefined); choose(undefined); why(''); text(''); showCustomer(undefined)
    focusSoon(() => caseOpener.current?.isConnected ? caseOpener.current : listHeading.current)
  }
  const data = rows
  const groups = boardGroups(stages, rows)
  // E05: an administrator hands over any conversation with an owner; an employee only their own.
  const movable = (r: QueueRow) => r.mode === 'human' && !r.closed_at && (user.role === 'admin' || r.assignee === user.member)
  const contact = selected && contactLine(selected.chat.contacts, selected.chat.contact_source)
  // Decision 2 of the 0.77 plan: after an approved cancellation the card offers «Отказ»; the server never closes the deal itself.
  const lostOption = selected?.deal.enabled ? selected.deal.available.find(o => o.kind === 'lost') : undefined
  const take = (r: QueueRow) => <button className="primary" onClick={() => run(() => command(r, {action: 'take'}))}>{uiText("Взять диалог")}</button>
  /** The server decides: a request that left the sales queue meanwhile (taken by someone else, changed or cancelled
   *  by the guest, a person called, the chat closed) is refused, so the queue is reloaded and says why it may be. */
  async function takeRequest(r: QueueRow) {
    try { await command(r, {action: 'take_request'}) } catch (e) {
      if (e instanceof ApiError && (e.code === 'not_found' || e.code === 'request_not_available')) {
        await load()
        throw Error(uiText("Заявка больше не ждёт сотрудника: её взял другой сотрудник, гость её меняет или разговор закрыт. Очередь обновлена."))
      }
      throw e
    }
    note(uiText("Заявка закреплена за вами: ассистент остановлен, отвечаете вы."))
  }
  const takeSale = (r: QueueRow) => <button className="primary" onClick={() => run(() => takeRequest(r))}>{uiText("Взять заявку")}</button>
  const card = (r: QueueRow) => <div className={'line ops-case' + (selected?.row.id === r.id ? ' ops-case--active' : '')} key={r.id} draggable={view === 'board' && !!r.deal_stage && r.openable!==false}
    onDragStart={e => e.dataTransfer.setData('text/plain', r.id)}>
    <div className="ops-case__body">
      <div className="ops-badges"><span className="ops-id">№ {r.case_number}</span>
        <span className={'ops-pill ops-mode-' + r.mode}>{modeName[r.mode] ?? r.mode}</span>
        {r.closed_at && <span className="ops-pill">{uiText("Закрыта")}</span>}{r.deal_review && <span className="ops-pill ops-warn">{uiText("Нужен пересмотр")}</span>}</div>
      <b className="ops-case__title">{r.customer || uiText("Свободный диалог")}</b>
      <small className="ops-meta">{r.stage_title && <>{r.stage_title} · </>}v{r.version} · {r.id.slice(0, 8)}</small>
      <small className="next ops-next">{uiText("Дальше: ")}{workLabel(r.work,r.next)}</small>
      {r.cases_in_chat > 1 && <small>{uiText("Заявок в разговоре: ")}{r.cases_in_chat}</small>}
      {r.due_at && <small className={r.overdue ? 'overdue' : undefined}>{dueLabel(r.due_at, !!r.overdue)}</small>}
      {movable(r) && <label className="inline row"><input type="checkbox" checked={picked.includes(r.chat_id)}
        onChange={() => pick(list => list.includes(r.chat_id) ? list.filter(c => c !== r.chat_id) : [...list, r.chat_id])}/>{uiText("Передать разговор")}</label>}</div>
    {r.sale && !r.assignee && !r.closed_at && user.role==='employee' && (r.work?.code==='sales'||r.openable===false) ? takeSale(r)
      : r.mode === 'waiting' && !r.closed_at && !r.assignee && user.role==='employee' && (r.work?.code==='takeover'||r.openable===false) ? take(r)
      : view === 'board' && r.deal_stage && stages.some(s => s.id === r.deal_stage) ? <button onClick={() => openToMove(r)}>{uiText("Открыть и перевести")}</button>
      : <button aria-pressed={selected?.row.id === r.id} onClick={e => openCase(r, e.currentTarget)}>{uiText("Открыть")}</button>}
  </div>

  return <div className="ops-screen"><div className="spread ops-heading"><div><span className="ops-kicker">{uiText("Рабочая очередь")}</span><h1 ref={listHeading} tabIndex={-1}>{uiText("Заявки")}</h1>
    <p>{uiText("Выберите обращение, проверьте следующий шаг и ответьте гостю.")}</p></div>
    <div className="row">
      {version && <div className="row" role="group" aria-label={uiText("Вид очереди")}>
        <button aria-pressed={view === 'list'} onClick={() => setView('list')}>{uiText("Список")}</button>
        <button aria-pressed={view === 'board'} onClick={() => setView('board')}>{uiText("Доска")}</button></div>}
      <button className="primary" ref={createOpener} aria-expanded={creating} onClick={() => setCreating(c => !c)}>{uiText("Новое обращение")}</button>
      <button onClick={() => run(async () => { await load(); if (selected) await read(selected.row) })}>{uiText("Обновить")}</button></div></div>
    {creating && <StaffIntake code={code} run={run} fetch={fetch} note={note} done={created}
      close={() => { setCreating(false); focusSoon(() => createOpener.current) }}/>}
    <div className="ops-tools" role="group" aria-label={uiText("Фильтры очереди")}>
      <div className="ops-presets" role="group" aria-label={uiText("Быстрый выбор")}>
        {presets.map(p => <button key={p.id} type="button" aria-pressed={matchesPreset(filters, p)} onClick={() => updateFilters(applyPreset(filters, p))}>{p.label}</button>)}
      </div>
      <form className="ops-search" role="search" aria-label={uiText("Поиск в очереди")} onSubmit={e => { e.preventDefault(); setSearch(draft.trim()) }}>
        <label><span>{uiText("Клиент или контакт")}</span><input type="search" aria-label={uiText("Поиск по клиентам и контактам")} placeholder={uiText("Имя, телефон или почта")} maxLength={100} value={draft} onChange={e => type(e.target.value)}/></label>
        <button>{uiText("Найти")}</button>{search && <button type="button" onClick={() => { type(''); setSearch('') }}>{uiText("Сбросить поиск")}</button>}
      </form>
      <div className="ops-selects">
      <label>{uiText("Версия")}<select aria-label={uiText("Версия")} value={version} onChange={e => setVersion(e.target.value)}>
        <option value="">{uiText("Все версии")}</option>{known.map(v => <option key={v} value={v}>v{v}</option>)}</select></label>
      <label>{uiText("Режим")}<select aria-label={uiText("Режим")} value={mode} onChange={e => {setMode(e.target.value);setAttention('')}}>
        <option value="">{uiText("Любой")}</option><option value="waiting">{uiText("Ждёт сотрудника")}</option><option value="human">{uiText("У сотрудника")}</option>
        <option value="auto">{uiText("Автоматически")}</option></select></label>
      <label>{uiText("Закрытые")}<select aria-label={uiText("Закрытые")} value={closed} onChange={e => {setClosed(e.target.value);setAttention('')}}>
        <option value="all">{uiText("Все")}</option><option value="0">{uiText("Открытые")}</option><option value="1">{uiText("Закрытые")}</option></select></label>
      </div>
      {hasFilters && <div className="ops-applied"><span>{uiText("Отбор: ")}{[
        version && 'v' + version, mode && modeName[mode],
        closed !== 'all' && (closed === '0' ? uiText("Открытые") : uiText("Закрытые")),
        overdue && uiText("Просроченные"), attention&&presets.find(p=>p.id===attention)?.label, search && '«' + search + '»',
      ].filter(Boolean).join(' · ')}</span><button type="button" onClick={resetFilters}>{uiText("Сбросить все фильтры")}</button></div>}
    </div>
    <Notifications fetch={fetch} stamp={String(stamp)} overdueOnly={overdue} toggleOverdue={() => {setAttention('');setOverdue(o=>!o)}}/>
    {user.role === 'admin' && <UnresolvedBookings fetch={fetch} stamp={stamp} openCase={id=>run(()=>linked(id))}/>}
    {user.role === 'admin' && <GuestRequests fetch={fetch} stamp={stamp} openCase={id=>run(()=>linked(id))}/>}
    {picked.length > 0 && <Transfer chats={picked} me={user.member} run={run} fetch={fetch} note={note} clear={() => pick([])}
      done={async () => { await load(); if (selected) await read(selected.row).catch(() => select(undefined)) }}/>}
    <p className="ops-rule">{uiText("Этап относится к конкретной заявке. Если взять диалог, за вами закрепятся все заявки этого разговора.")}</p>
    <div className="ops-results" aria-live="polite">{loadState === 'loading' ? uiText("Загружаем очередь…") : loadState === 'error' ? uiText("Не удалось обновить очередь.") : uiText("Загружено заявок: ") + data.length + (cursor ? uiText(" · есть ещё") : '')}</div>
    {loadState === 'error' && <button type="button" onClick={() => fetch(load)}>{uiText("Повторить загрузку очереди")}</button>}
    {view === 'board' && <div className="board ops-board" aria-label={uiText("Заявки по этапам")}>{groups.map(s =>
      <section key={s.id === null ? 'restricted' : 'stage:' + s.id} className="panel column" aria-label={uiText("Колонка ") + s.title}
        onDragOver={e => { if (s.id !== null) e.preventDefault() }} onDrop={e => { if (s.id !== null) { e.preventDefault(); dropOn(e.dataTransfer.getData('text/plain'), s.id) } }}>
        <div className="ops-column-heading"><h3>{s.title}</h3><span aria-label={uiText("Загружено заявок: ") + s.rows.length}>{s.rows.length}</span></div>
        {s.rows.map(card)}{!s.rows.length && <small>{uiText("Нет загруженных заявок")}</small>}
      </section>)}</div>}
    {view === 'board' && !groups.length && loadState === 'ready' && <p className="ops-empty">{uiText("Нет доступных заявок и этапов для выбранной версии.")}</p>}
    {view === 'board' && cursor && <button onClick={() => run(more)}>{uiText("Показать ещё")}</button>}
    <div className={'columns ops-columns' + (view === 'board' ? ' ops-columns--board' : '')}>
      {view === 'list' && <section className="panel ops-list" aria-label={uiText("Очередь")}>
        <h2>{uiText("Список обращений")}</h2>
        {loadState === 'ready' && !data.length && <div className="ops-empty"><strong>{search ? uiText("Совпадений нет") : overdue ? uiText("Просроченных заявок нет") : uiText("Пока нет доступных обращений")}</strong>
          <p>{hasFilters ? uiText("Попробуйте другой отбор или сбросьте фильтры.") : uiText("Новые обращения появятся здесь. Чтобы записать запрос вручную, нажмите «Новое обращение».")}</p></div>}
        {data.map(card)}
        {cursor && <button onClick={() => run(more)}>{uiText("Показать ещё")}</button>}
      </section>}
      {selected ? <article className="panel ops-detail" ref={cardRef} tabIndex={-1} aria-label={uiText("Карточка заявки")}>
        <div className="spread"><div><span className="ops-kicker">{uiText("Заявка № ")}{selected.row.case_number}</span>
          <h2>{selected.deal.title || uiText("Без воронки")}</h2><small>v{selected.row.version} · {selected.row.id.slice(0, 8)}</small></div>
          <button type="button" onClick={closeCard}>{uiText("Закрыть карточку")}</button></div>
        {rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).length > 0 && <div className="row">
          <small>{uiText("Другие заявки этого разговора:")}</small>
          {rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).map(r =>
            <button key={r.id} onClick={() => run(async () => { await read(r) })}>№ {r.case_number} · {r.stage_title ?? uiText("без этапа")}</button>)}</div>}
        {search && selected.row.cases_in_chat > 1 + rows.filter(r => r.chat_id === selected.row.chat_id && r.id !== selected.row.id).length &&
          <small>{uiText("Часть заявок этого разговора скрыта поиском. Сбросьте поиск, чтобы увидеть все.")}</small>}
        <OperatorNext work={selected.row.work} chat={selected.chat} deal={selected.deal} due={selected.row.due_at} overdue={selected.row.overdue}
          openDialogue={openDialogue?()=>openDialogue(selected.row.chat_id,selected.row.profile??code):undefined}
          claim={selected.row.sale&&!selected.row.assignee?()=>run(()=>takeRequest(selected.row)):undefined}/>
        {selected.chat.mode === 'waiting' && !selected.chat.closed_at && take(selected.row)}
        {(selected.row.origin_id||selected.row.replacement_id)&&<div className="row">
          {selected.row.origin_id&&<button type="button" onClick={()=>run(()=>linked(selected.row.origin_id!))}>{w('replacement')} №{selected.row.replaces}</button>}
          {selected.row.replacement_id&&<button type="button" onClick={()=>run(()=>linked(selected.row.replacement_id!))}>{w('replaced')} №{selected.row.replaced_by}</button>}</div>}
        {user.role === 'admin' && selected.chat.owner_unavailable && <div className="confirm" role="alert" id="case-owner" tabIndex={-1}>
          <b>{uiText("Владелец недоступен")}</b>
          <small>{uiText("Сотрудник, у которого этот диалог, отключён. Заберите диалог себе, чтобы гость не остался без ответа. Сервер проверит, что владелец за это время не сменился.")}</small>
          <button className="primary" onClick={() => run(async () => {
            await command(selected.row, {action: 'recover_owner', expected_owner: selected.chat.owner, expected_epoch: selected.chat.owner_epoch}, false, true)
            note(uiText("Диалог теперь у вас."))
          })}>{uiText("Забрать диалог себе")}</button></div>}
        {contact && <div className="line">{contact.label}<b>{contact.value}</b></div>}
        {selected.chat.customer && <button onClick={() => showCustomer(selected.chat.customer)}>{uiText("Карточка клиента")}</button>}
        {customer && <CustomerCard id={customer} stamp={[selected.chat.revision, selected.chat.mode, selected.deal.revision].join(':')}
          fetch={fetch} run={run} close={() => showCustomer(undefined)}
          open={async row => { showCustomer(undefined); why(''); text(''); await read(row) }}/>}
        <CaseSummary chat={selected.chat} deal={selected.deal} form={selected.form} version={selected.row.version} me={user.member} role={user.role}/>
        <CaseHandoffContext key={"handoff-"+selected.row.id} caseId={selected.row.id} stamp={[selected.chat.revision,selected.chat.mode,selected.deal.revision,stamp].join(":")}/>
        <BookingPanel key={'booking-' + selected.row.id} caseId={selected.row.id} admin={user.role === 'admin'} run={run} fetch={fetch} note={note}
          stamp={[selected.chat.revision, selected.deal.revision, stamp].join(':')} changed={() => refreshCard(selected.row)}
          blocked={!!selected.row.booking_blocked} inactive={!!selected.chat.closed_at||!!(selected.deal.enabled&&selected.deal.kind&&selected.deal.kind!=='open')}
          interpreting={!!selected.chat.interpreting}/>
        <AftercarePanel key={'aftercare-' + selected.row.id} row={selected.row} admin={user.role === 'admin'}
          run={run} fetch={fetch} note={note} stamp={[selected.chat.revision, selected.deal.revision, stamp].join(':')}
          changed={() => refreshCard(selected.row)} inactive={!!selected.chat.closed_at||!!selected.chat.interpreting}
          approveBlocked={selected.row.work?.code==='blocked_change'||!!(selected.deal.enabled&&selected.deal.kind&&selected.deal.kind!=='open')}
          offerLost={lostOption ? () => { intentOpener.current = null; choose(lostOption); why(uiText("Гость отменил заявку после подачи (отмена одобрена)")) } : null}/>
        <IntakeRecord key={'intake-' + selected.row.id} caseId={selected.row.id} run={run} fetch={fetch} note={note}/>
        {selected.deal.enabled && <>
          <h3 id="case-transitions" tabIndex={-1}>{uiText("Куда можно перевести")}</h3>
          <div className="row transitions">{selected.deal.available.map(x => <button key={x.to} id={'case-transition-'+x.to} aria-pressed={intent?.to === x.to} onClick={e => { intentOpener.current = e.currentTarget; choose(x); why('') }}>{x.title}</button>)}</div>
          {!selected.deal.available.length && <small>{uiText("Для вашей роли нет доступного перехода.")}</small>}
          {selected.deal.unavailable.map(x => <small key={x.to}>{x.title} · {explain[x.blocked_by!]}</small>)}
          {intent && <form className="confirm" data-transition-confirm aria-label={uiText("Подтверждение перехода")} onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); closeIntent() } }}
            onSubmit={e => { e.preventDefault(); run(() => command(selected.row, {to: intent.to, expected_revision: selected.deal.revision, expected_case_revision: selected.deal.case_revision, ...(intent.reason_required ? {reason: reason.trim()} : {})}, true)) }}>
            <b>{selected.deal.title} → {intent.title}</b><small>{uiText("Escape — отменить переход.")}</small>
            {intent.reason_required && <label>{uiText("Причина")}<textarea required maxLength={500} value={reason} onChange={e => why(e.target.value)}/></label>}
            <button className="primary" disabled={intent.reason_required && !reason.trim()}>{uiText("Подтвердить переход")}</button></form>}
          <details><summary>{uiText("История переходов · ")}{selected.deal.history.length}</summary>{selected.deal.history.map(h => <p key={h.revision}>{stages.find(x => x.id === h.source)?.title ?? stageNames[h.source] ?? h.source} → {stages.find(x => x.id === h.target)?.title ?? stageNames[h.target] ?? h.target} {h.reason}</p>)}</details></>}
        <CaseService key={'service-'+selected.row.id} caseId={selected.row.id} run={run} fetch={fetch} note={note} changed={()=>refreshCard(selected.row)}/>
        <CaseLog chat={selected.chat} form={selected.form}/>
        {selected.chat.mode === 'human' && selected.chat.owner === user.member && !selected.chat.closed_at && <form className="row" onSubmit={e => { e.preventDefault(); run(() => command(selected.row, {action: 'reply', text: reply.trim()})) }}>
          <input aria-label={uiText("Ответ гостю")} placeholder={uiText("Ответ гостю")} required value={reply} onChange={e => text(e.target.value)}/><button disabled={!reply.trim()}>{uiText("Ответить")}</button></form>}
      </article> : view === 'list' && <div className="placeholder ops-empty ops-card-hint"><span className="ops-kicker">{uiText("Карточка заявки")}</span><strong>{uiText("Выберите обращение в очереди")}</strong><p>{uiText("Здесь появятся этап, сроки, история и доступные вам действия.")}</p></div>}
    </div></div>
}
