import {channelLabel, filtersFor, fullTime, isUnread, matches, modeBadge, timeLabel} from './inboxRules'
import type {Filter, InboxItem, Seen} from './inboxRules'
import type {Role} from './api'
import {LIST_SECONDS} from './dialogueHooks'

type Props = {role: Role, me: string, filter: Filter, setFilter: (f: Filter) => void, items: InboxItem[], loaded: boolean,
  next: string | null, more: () => void, search: string, setSearch: (s: string) => void, selected: string | null,
  select: (item: InboxItem, keyboard: boolean) => void, seen: Seen, error: string}

function Row({item, me, current, unread, select}: {item: InboxItem, me: string, current: boolean, unread: boolean, select: (keyboard: boolean) => void}) {
  const channel = channelLabel(item.channel)
  return <li><button type="button" aria-current={current ? 'true' : undefined} onClick={e => select(e.detail === 0)} data-chat={item.chat_id}>
    <span className="conv-top"><b><span aria-hidden="true">{channel.icon} </span>{item.display_name}</b>
      <time dateTime={item.last_at ?? undefined} title={fullTime(item.last_at)}>{timeLabel(item.last_at)}</time></span>
    <span className="conv-preview">{item.openable ? item.preview ?? 'Сообщений пока нет' : 'Содержимое скрыто: диалог не закреплён за вами'}</span>
    <span className="badges"><span className="badge">{channel.title}</span>
      <span className={'badge mode-' + (item.closed_at ? 'closed' : item.mode)}>{modeBadge(item, me)}</span>
      {item.interpreting && <span className="badge typing-badge">готовит ответ…</span>}
      {unread && <><span className="dot" aria-hidden="true">●</span><span className="sr-only">есть новые сообщения</span></>}</span>
  </button></li>
}

/** Left column: tabs by who leads the dialogue, search in the loaded list, the conversations and «Показать ещё». */
export function DialogueList({role, me, filter, setFilter, items, loaded, next, more, search, setSearch, selected, select, seen, error}: Props) {
  const shown = items.filter(item => matches(item, search))
  return <section className="panel dialogue-list" aria-label="Список диалогов">
    <div className="row tabs" role="group" aria-label="Какие диалоги показать">
      {filtersFor(role).map(([id, title]) => <button key={id} type="button" aria-pressed={filter === id} onClick={() => setFilter(id)}>{title}</button>)}</div>
    <label className="sr-label">Поиск по загруженным диалогам
      <input type="search" value={search} maxLength={100} placeholder="Имя, текст или № заявки" onChange={e => setSearch(e.target.value)}/></label>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {loaded && !items.length && <p>{filter === 'waiting' ? 'Никто не ждёт сотрудника.' : filter === 'mine' ? 'За вами пока нет диалогов.'
      : filter === 'assistant' ? 'Ассистент сейчас не ведёт ни одного диалога.' : 'Диалогов пока нет. Напишите боту в Telegram или откройте веб-чат.'}</p>}
    {loaded && items.length > 0 && !shown.length && <p>Среди загруженных диалогов совпадений нет.</p>}
    {!loaded && <p>Загружаем диалоги…</p>}
    <ul className="conversations">{shown.map(item => <Row key={item.chat_id} item={item} me={me} current={item.chat_id === selected}
      unread={item.chat_id !== selected && isUnread(item, seen)} select={keyboard => select(item, keyboard)}/>)}</ul>
    {next && <button type="button" onClick={more}>Показать ещё</button>}
    <small>Список обновляется каждые {LIST_SECONDS} секунд. Отметка новых сообщений хранится только в этом браузере.</small>
  </section>
}
