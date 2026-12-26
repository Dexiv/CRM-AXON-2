import {t as uiText} from './i18n/locale'
import {useEffect,useState,useRef} from 'react'
import {api,root} from './api'
import type {User} from './api'
import type {InboxPage} from './inboxRules'
import {w} from './operations/workbench'
import {focusSoon} from './focus'
import {markSeen, readSeen, seenKey, writeSeen} from './inboxRules'
import type {InboxItem, Seen} from './inboxRules'
import {LIST_SECONDS, THREAD_SECONDS, useInbox, useThread} from './dialogueHooks'
import {DialogueList} from './DialogueList'
import {DialogueThread} from './DialogueThread'
import {DialoguePanel} from './DialoguePanel'
import type {Run} from './shared'
import {staffChatUrl} from './chat/chatRules'
import './mailbox.css'

type Props = {user:User,org:string,code:string,run:Run,note:(s:string)=>void,openCase:(caseId:string,profile?:string)=>void,initialChat?:string,consumed?:()=>void}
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
export function Dialogues({user,org,code,run,note,openCase,initialChat,consumed}:Props) {
  const [search, setSearch] = useState('')
  const [selected, setSelected] = useState<InboxItem | null>(null)
  const list=useInbox(run,(items,revoked)=>setSelected(s=>revoked?null:s&&(items.find(i=>i.chat_id===s.chat_id)??s)))
  const chatId = selected?.chat_id ?? null
  const {thread,error,revoked,refresh,older}=useThread(chatId,!!selected?.openable)
  const [accessNotice,setAccessNotice]=useState('')
  const linkTicket=useRef(0)
  useEffect(()=>{if(revoked){setAccessNotice(error);setSelected(null);list.invalidate()}},[revoked,error])
  useEffect(()=>{
    if(!initialChat)return
    consumed?.()
    const ticket=++linkTicket.current
    api<InboxPage>(root+'/part1/inbox?chat='+encodeURIComponent(initialChat)).then(data=>{
      if(ticket!==linkTicket.current)return
      const found=data.conversations[0]
      if(!found||found.profile!==code){setSelected(null);setAccessNotice(w('dialogueUnavailable'));return}
      select(found,true)
    }).catch(e=>{
      if(ticket===linkTicket.current&&!(e instanceof Error&&e.name==='AbortError')){
        setSelected(null);setAccessNotice(w('dialogueUnavailable'))
      }
    })
  },[initialChat])
  const seen = useSeen(org, user.member, chatId, thread?.messages[thread.messages.length - 1]?.created_at ?? null)

  /** Keyboard users go on to the thread; on narrow screens the thread below the list is scrolled into view. */
  function select(item: InboxItem, keyboard: boolean) {
    linkTicket.current++;setSelected(item);setAccessNotice('')
    if (keyboard) focusSoon(() => document.getElementById('thread-title'))
    else if (window.matchMedia?.(NARROW).matches) requestAnimationFrame(() => document.getElementById('thread-title')?.scrollIntoView({block: 'start'}))
  }
  const changed = () => { list.invalidate(); refresh() }
  const taken = () => {
    list.invalidate()
    setSelected(s => s && {...s, openable: true, mode: 'human', owner: user.member, owner_name: user.name})
  }
  return <><div className="mailbox-heading"><div><span className="mailbox-eyebrow">{uiText("Работа с гостями")}</span><h1>{uiText("Диалоги")}</h1>
    <p>{uiText("Переписка из всех каналов, ответственный и заявки по каждому обращению.")}</p></div>
    {/* The visitor's page as a website would link it; a new tab, so this screen and its polling stay as they are. */}
    {user.profiles.some(p=>p.code===code&&p.schema===1)&&(code==='hotel'||code==='sport')&&<a className="mailbox-public-link" href={staffChatUrl(org,code)} target="_blank" rel="noopener noreferrer">{uiText("Открыть веб-чат сайта ")}<span aria-hidden="true">↗</span></a>}</div>
    {accessNotice&&<p className="inline-error" role="alert">{accessNotice}</p>}
    <div className="inbox">
      <DialogueList role={user.role} me={user.member} filter={list.filter} setFilter={list.choose} items={list.items} loaded={list.loaded}
        next={list.next} more={list.more} search={search} setSearch={setSearch} selected={chatId} select={select} seen={seen} error={list.error}/>
      {selected ? <DialogueThread key={selected.chat_id} item={selected} thread={thread} error={error} me={user.member} role={user.role}
        run={run} older={older} refresh={refresh} changed={changed} taken={taken}/>
        : <div className="panel mailbox-empty dialogue-thread"><span className="mailbox-empty-icon" aria-hidden="true">
            <svg width="27" height="27" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
              <path d="M4 4.5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-9l-5.5 4v-4H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1Z"/><path d="M7 8.5h10M7 12h6"/></svg>
          </span><h2>{uiText("Переписка с гостем")}</h2><p>{uiText("Выберите диалог в списке, чтобы открыть историю, ответить или перейти к заявке.")}</p>
          <small>{uiText("Автообновление: список каждые ")}{LIST_SECONDS}{uiText(" с, переписка каждые ")}{THREAD_SECONDS}{uiText(" с.")}</small></div>}
      {selected && <DialoguePanel key={'panel-' + selected.chat_id} item={selected} thread={thread} me={user.member} run={run} note={note}
        openCase={openCase} changed={changed}/>}
    </div></>
}
