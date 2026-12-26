import {t as uiText} from './i18n/locale'
/** «Диалоги»: polling hooks, the open thread and local error handling (errors are shown next to their source). */
import {useEffect, useRef, useState} from 'react'
import {api, ApiError, root} from './api'
import type {Run} from './shared'
import {startPolling} from './poller'
import type {Poller} from './poller'
import {mergeList, mergeMessages, pollAfter} from './inboxRules'
import type {Filter, InboxItem, InboxPage, Thread} from './inboxRules'

export const LIST_SECONDS = 5
export const THREAD_SECONDS = 2

const aborted = (e: unknown) => e instanceof Error && e.name === 'AbortError'
export const message = (e: unknown) => e instanceof Error ? e.message : uiText("Проверьте соединение.")

/** Polls `task` every `seconds` (first round at once), paused while the page is hidden, restarted when `key` changes,
 *  stopped on unmount. Returns a function that asks for a round now (after a command). */
export function usePolling(task: () => Promise<void>, seconds: number, key: unknown, enabled = true): () => void {
  const latest = useRef(task)
  latest.current = task
  const poller = useRef<Poller | null>(null)
  useEffect(() => {
    if (!enabled) return
    const p = startPolling({interval: seconds * 1000, task: () => latest.current(), hidden: () => document.hidden})
    poller.current = p
    const wake = () => { if (!document.hidden) p.now() }
    document.addEventListener('visibilitychange', wake)
    p.now()
    return () => { p.stop(); document.removeEventListener('visibilitychange', wake); if (poller.current === p) poller.current = null }
  }, [seconds, key, enabled])
  return () => poller.current?.now()
}

/** A user command whose error is shown next to the control that started it (not in the page banner). */
export const guarded = (run: Run, show: (s: string) => void) => (job: () => Promise<void>) => run(async () => {
  show('')
  try { await job() } catch (e) { if (!aborted(e)) show(message(e)) }
})

/** One event key per command body until it succeeds: a repeated click or a retry after a lost answer is idempotent. */
export function useEventKey() {
  const last = useRef<{body: string, id: string} | null>(null)
  return {
    key(body: unknown) {
      const text = JSON.stringify(body)
      if (last.current?.body !== text) last.current = {body: text, id: crypto.randomUUID()}
      return last.current.id
    },
    reset() { last.current = null },
  }
}

/** The open conversation: the newest page first, then every 2 s only what is new (and what is still being delivered);
 *  older history on demand. A late answer for a conversation that is no longer open is dropped, and nothing of the
 *  previous conversation is returned while the new one loads. */
export function useThread(chatId: string | null, enabled: boolean) {
  const [thread, setThread] = useState<Thread | null>(null)
  const [error, setError] = useState<{chat: string | null, text: string,revoked?:boolean}>({chat: null, text: ''})
  const current = useRef(chatId)
  const latest = useRef<Thread | null>(null)
  current.current = chatId

  function keep(next: Thread | null) { latest.current = next; setThread(next) }
  useEffect(() => { keep(null) }, [chatId,enabled])

  async function poll() {
    const id = current.current
    if (!id || !enabled) return
    const known = latest.current?.chat_id === id ? latest.current : null
    try {
      const data = await api<Thread>(root + '/part1/inbox/' + id + (known ? '?after=' + pollAfter(known.messages) : ''))
      const base = latest.current?.chat_id === id ? latest.current : null
      // A delta (after=) only makes sense on top of the page it was asked for.
      if (current.current !== id || (known && !base)) return
      keep(base ? {...data, messages: mergeMessages(base.messages, data.messages), more_before: base.more_before} : data)
      setError({chat: id, text: ''})
    } catch (e) {
      if (current.current !== id || aborted(e)) return
      if (e instanceof ApiError && ['not_found','denied'].includes(e.code)) {
        keep(null)
        setError({chat:id,revoked:true,text:uiText("Диалог вам больше недоступен: его передали другому сотруднику или доступ изменился.")})
      } else setError({chat: id, text: uiText("Не удалось обновить диалог: ") + message(e)})
    }
  }
  const refresh = usePolling(poll, THREAD_SECONDS, chatId, enabled && !!chatId)

  async function older() {
    const id = current.current
    const base = latest.current
    if (!id || !base || base.chat_id !== id || !base.messages.length) return
    const data = await api<Thread>(root + '/part1/inbox/' + id + '?before=' + base.messages[0].seq)
    const now = latest.current
    if (current.current !== id || !now || now.chat_id !== id) return
    keep({...now, messages: mergeMessages(now.messages, data.messages), more_before: data.more_before})
  }
  return {thread:enabled&&thread?.chat_id===chatId?thread:null,error:error.chat===chatId?error.text:'',revoked:error.chat===chatId&&!!error.revoked,refresh,older}
}

/** The conversation list of one filter: the first page every 5 s merged with pages loaded by «Показать ещё».
 *  invalidate() drops answers to requests sent before a command and asks for a fresh round. */
export function useInbox(run: Run, onFresh: (items:InboxItem[],revoked?:boolean)=>void) {
  const [filter, setFilter] = useState<Filter>('all')
  const [items, setItems] = useState<InboxItem[]>([])
  const [next, setNext] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const shown = useRef({filter, items, next})
  shown.current = {filter, items, next}
  const generation = useRef(0)
  const fresh = useRef(onFresh)
  fresh.current = onFresh

  async function poll() {
    const asked = shown.current.filter
    const started = generation.current
    try {
      const page = await api<InboxPage>(root + '/part1/inbox?filter=' + asked)
      if (shown.current.filter !== asked || generation.current !== started) return
      const merged = mergeList(shown.current.items, page.conversations, page.next, shown.current.next)
      setItems(merged.items); setNext(merged.next); setLoaded(true); setError('')
      fresh.current(merged.items)
    } catch (e) {
      if(shown.current.filter===asked&&!aborted(e)){
        if(e instanceof ApiError&&['denied','not_found'].includes(e.code)){setItems([]);setNext(null);setLoaded(true);fresh.current([],true)}
        setError(uiText("Не удалось обновить список: ")+message(e))
      }
    }
  }
  const refresh = usePolling(poll, LIST_SECONDS, filter)
  function choose(f: Filter) { setItems([]); setNext(null); setLoaded(false); setFilter(f) }
  const more = () => guarded(run, setError)(async () => {
    const asked = shown.current
    if (!asked.next) return
    const page = await api<InboxPage>(root + '/part1/inbox?filter=' + asked.filter + '&cursor=' + encodeURIComponent(asked.next))
    if (shown.current.filter !== asked.filter) return
    setItems(list => [...list, ...page.conversations.filter(c => !list.some(x => x.chat_id === c.chat_id))]); setNext(page.next)
  })
  const invalidate = () => { generation.current++; refresh() }
  return {filter, choose, items, next, loaded, error, more, invalidate}
}
