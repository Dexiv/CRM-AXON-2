import {systemText} from './i18n/system'
import {t as uiText} from './i18n/locale'
import {useState} from 'react'
import {channelLabel, filtersFor, fullTime, isUnread, modeBadge, timeLabel} from './inboxRules'
import type {Filter, InboxItem, Seen} from './inboxRules'
import type {Role} from './api'
import {LIST_SECONDS} from './dialogueHooks'
import {channelOptions, filterInbox} from './inboxView'

type Props = {role: Role, me: string, filter: Filter, setFilter: (f: Filter) => void, items: InboxItem[], loaded: boolean,
  next: string | null, more: () => void, search: string, setSearch: (s: string) => void, selected: string | null,
  select: (item: InboxItem, keyboard: boolean) => void, seen: Seen, error: string}

function Row({item, me, current, unread, select}: {item: InboxItem, me: string, current: boolean, unread: boolean, select: (keyboard: boolean) => void}) {
  const channel = channelLabel(item.channel)
  return <li><button type="button" aria-current={current ? 'true' : undefined} onClick={e => select(e.detail === 0)} data-chat={item.chat_id}>
    <span className="conv-top"><b><span aria-hidden="true">{channel.icon} </span>{item.display_name}</b>
      <time dateTime={item.last_at ?? undefined} title={fullTime(item.last_at)}>{timeLabel(item.last_at)}</time></span>
    <span className="conv-preview">{item.openable ? (item.preview!==null&&item.last_author==="system"?systemText(item.preview):item.preview) ?? uiText("Сообщений пока нет") : uiText("Содержимое скрыто: диалог не закреплён за вами")}</span>
    <span className="badges"><span className="badge">{channel.title}</span>{item.profile&&<span className="badge operator-profile">{item.profile}</span>}
      <span className={'badge mode-' + (item.closed_at ? 'closed' : item.mode)}>{modeBadge(item, me)}</span>
      {item.interpreting && <span className="badge typing-badge">{uiText("готовит ответ…")}</span>}
      {unread && <><span className="dot" aria-hidden="true">●</span><span className="sr-only">{uiText("есть новые сообщения")}</span></>}</span>
  </button></li>
}

/** Left column: tabs by who leads the dialogue, search in the loaded list, the conversations and «Показать ещё». */
export function DialogueList({role, me, filter, setFilter, items, loaded, next, more, search, setSearch, selected, select, seen, error}: Props) {
  const [channel, setChannel] = useState('')
  const [unreadOnly, setUnreadOnly] = useState(false)
  const active = Boolean(channel || unreadOnly || search)
  const shown = filterInbox(items, search, channel, unreadOnly, seen)
  const reset = () => {setChannel(''); setUnreadOnly(false); setSearch('')}
  return <section className="panel dialogue-list" aria-label={uiText("Список диалогов")}>
    <div className="mailbox-caption"><span>{uiText("Входящие")}</span><span className="mailbox-tally" aria-label={uiText("Загружено диалогов")}>{loaded ? items.length : '…'}</span></div>
    <div className="row tabs" role="group" aria-label={uiText("Какие диалоги показать")}>
      {filtersFor(role).map(([id, title]) => <button key={id} type="button" aria-pressed={filter === id} onClick={() => {if (filter !== id) setFilter(id)}}>{uiText(title)}</button>)}</div>
    <label className="sr-label">{uiText("Поиск по загруженным диалогам")}<input id="inbox-search" type="search" value={search} maxLength={100} placeholder={uiText("Имя, текст или № заявки")} onChange={e => setSearch(e.target.value)}/></label>
    <div className="mailbox-controls">
      <label className="mailbox-channel">{uiText("Канал")}<select value={channel} onChange={e => setChannel(e.target.value)}>
        <option value="">{uiText("Все каналы")}</option>{channelOptions(items, channel).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
      </select></label>
      <label className="mailbox-unread"><input type="checkbox" checked={unreadOnly} onChange={e => setUnreadOnly(e.target.checked)}/>{uiText("Только непрочитанные")}</label>
    </div>
    {active && <div className="mailbox-result"><span role="status">{uiText("Показано: ")}{shown.length}{uiText(" из ")}{items.length}{uiText(" загруженных")}</span>
      <button type="button" onClick={reset}>{uiText("Сбросить фильтры")}</button></div>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {loaded && !items.length && <p>{filter === 'waiting' ? uiText("Никто не ждёт сотрудника.") : filter === 'mine' ? uiText("За вами пока нет диалогов.")
      : filter === 'assistant' ? uiText("Ассистент сейчас не ведёт ни одного диалога.") : uiText("Диалогов пока нет. Напишите боту в Telegram или откройте веб-чат.")}</p>}
    {loaded && items.length > 0 && !shown.length && <p>{uiText("Среди загруженных диалогов совпадений нет.")}{next ? uiText(" Можно загрузить ещё одну страницу.") : ''}</p>}
    {!loaded && <p>{uiText("Загружаем диалоги…")}</p>}
    <ul className="conversations">{shown.map(item => <Row key={item.chat_id} item={item} me={me} current={item.chat_id === selected}
      unread={item.chat_id !== selected && isUnread(item, seen)} select={keyboard => select(item, keyboard)}/>)}</ul>
    {next && <button type="button" onClick={more}>{uiText("Показать ещё")}</button>}
    <small>{uiText("Список обновляется каждые ")}{LIST_SECONDS}{uiText(" секунд. Отметка новых сообщений хранится только в этом браузере.")}</small>
  </section>
}
