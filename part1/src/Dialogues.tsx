import {useEffect, useState} from 'react'
import type {User} from './api'
import {focusSoon} from './focus'
import {markSeen, readSeen, seenKey, writeSeen} from './inboxRules'
import type {InboxItem, Seen} from './inboxRules'
import {LIST_SECONDS, THREAD_SECONDS, useInbox, useThread} from './dialogueHooks'
import {DialogueList} from './DialogueList'
import {DialogueThread} from './DialogueThread'
import {DialoguePanel} from './DialoguePanel'
import type {Run} from './shared'
import {staffChatUrl} from './chat/chatRules'

type Props = {user: User, org: string, run: Run, note: (s: string) => void, openCase: (caseId: string) => void}
const NARROW = '(max-width: 1100px)'

/** The client-only unread marker: the newest message of the open thread counts as seen while the page is visible. */
function useSeen(org: string, member: string, chatId: string | null, newest: string | null) {
  const key = seenKey(org, member)
  const [seen, setSeen] = useState<Seen>(() => readSeen(localStorage, key))
  useEffect(() => {
    if (chatId && newest && !document.hidden) setSeen(s => markSeen(s, chatId, newest))
  }, [chatId, newest])
  useEffect(() => { writeSeen(localStorage, key, seen) }, [key, seen])
  return seen
}

/** «Диалоги»: conversations of every channel (Telegram, web chat, staff-made) in three columns, kept fresh by polling. */
export function Dialogues({user, org, run, note, openCase}: Props) {
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<InboxItem | null>(null)
  const list = useInbox(run, items => setSelected(s => s && (items.find(i => i.chat_id === s.chat_id) ?? s)))
  const chatId = selected?.chat_id ?? null
  const {thread, error, refresh, older} = useThread(chatId, !!selected?.openable)
  const seen = useSeen(org, user.member, chatId, thread?.messages[thread.messages.length - 1]?.created_at ?? null)

  /** Keyboard users go on to the thread; on narrow screens the thread below the list is scrolled into view. */
  function select(item: InboxItem, keyboard: boolean) {
    setSelected(item)
    if (keyboard) focusSoon(() => document.getElementById('thread-title'))
    else if (window.matchMedia?.(NARROW).matches) requestAnimationFrame(() => document.getElementById('thread-title')?.scrollIntoView({block: 'start'}))
  }
  const changed = () => { list.invalidate(); refresh() }
  const taken = () => {
    list.invalidate()
    setSelected(s => s && {...s, openable: true, mode: 'human', owner: user.member, owner_name: user.name})
  }
  return <><div className="spread"><h1>Диалоги</h1>
    <small>Список обновляется каждые {LIST_SECONDS} с, открытый диалог — каждые {THREAD_SECONDS} с.</small>
    {/* The visitor's page as a website would link it; a new tab, so this screen and its polling stay as they are. */}
    <a href={staffChatUrl(org)} target="_blank" rel="noopener noreferrer">Открыть веб-чат сайта</a></div>
    <div className="inbox">
      <DialogueList role={user.role} me={user.member} filter={list.filter} setFilter={list.choose} items={list.items} loaded={list.loaded}
        next={list.next} more={list.more} search={search} setSearch={setSearch} selected={chatId} select={select} seen={seen} error={list.error}/>
      {selected ? <DialogueThread key={selected.chat_id} item={selected} thread={thread} error={error} me={user.member} role={user.role}
        run={run} older={older} refresh={refresh} changed={changed} taken={taken}/>
        : <div className="panel placeholder dialogue-thread">Выберите диалог в списке слева.</div>}
      {selected && <DialoguePanel key={'panel-' + selected.chat_id} item={selected} thread={thread} me={user.member} run={run} note={note}
        openCase={openCase} changed={changed}/>}
    </div></>
}
