/** The visitor's web chat: the greeting, the AXON 0.77 web session (opening key, restore, end), the guest's
 *  messages and commands through the core's guest API, and the history by polling (no push exists in AXON). */
import {useEffect, useRef, useState} from 'react'
import {api, ApiError, root} from '../api'
import type {Guest, Offer} from '../api'
import {anyChat} from '../guestSession'
import {useGuestSession} from '../useGuestSession'
import type {Opened} from '../useGuestSession'
import {usePolling, useEventKey} from '../dialogueHooks'
import {choicesOf, guestErrorText, visitorText, lastSeq, mergeGuestMessages, messageProblem, POLL_SECONDS, quoteOutcome} from './chatRules'
import type {ChatParams, ChatView, FieldSpec, GuestMessage} from './chatRules'

type Chat = Guest & {fields?: unknown}

/** A refusal in the visitor's words; an aborted request says nothing. */
export function errorText(e: unknown): string {
  if (e instanceof ApiError) return guestErrorText(e.code, e.message)
  if (e instanceof Error && e.name === 'AbortError') return ''
  return visitorText(e)
}

function useGreeting(params: ChatParams) {
  const [greeting, setGreeting] = useState<string | null>(null)
  const [unavailable, setUnavailable] = useState('')
  useEffect(() => {
    api<{text: string}>(root + '/part1/web-chat?profile=' + params.profile).then(r => setGreeting(r.text)).catch(e =>
      setUnavailable(e instanceof ApiError && ['not_found', 'invalid_input'].includes(e.code)
        ? 'Чат недоступен. Проверьте ссылку на страницу чата.' : 'Не удалось загрузить чат. ' + errorText(e)))
  }, [params.org, params.profile])
  return {greeting, unavailable}
}

export function useWebChat(params: ChatParams) {
  const {greeting, unavailable} = useGreeting(params)
  const session = useGuestSession(params.profile, anyChat, 'chat')
  const [chat, setChat] = useState<Chat | null>(null)
  const [view, setView] = useState<ChatView | null>(null)
  const [messages, setMessages] = useState<GuestMessage[]>([])
  const [sending, setSending] = useState<{text: string, from: number} | null>(null)
  const [quoted, setQuoted] = useState<Offer | null>(null)
  const [busy, setBusy] = useState(false)
  const [restoring, setRestoring] = useState(true)
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [info, setInfo] = useState('')
  const latest = useRef<GuestMessage[]>([])  // the history known so far: the next poll's cursor
  // Bumped whenever the page leaves a chat: an answer for an earlier chat arriving later is dropped.
  const generation = useRef(0)
  const messageKey = useEventKey()

  function reset(note: string) {
    generation.current++
    latest.current = []
    setChat(null); setView(null); setMessages([]); setQuoted(null); setPollError(''); setInfo(note)
  }
  async function poll(c: Chat | null = chat) {
    if (!c) return
    const g = generation.current
    try {
      const next = await api<ChatView>(root + '/chats/' + c.id + '?case_id=' + c.case_id + '&after=' + lastSeq(latest.current), undefined, c.token)
      if (g !== generation.current) return
      const merged = mergeGuestMessages(latest.current, next.messages)
      latest.current = merged
      setMessages(merged); setView(next); setPollError('')
      if (!next.offer) setQuoted(q => q && next.stage === 'offered' ? q : null)
    } catch (e) {
      if (g !== generation.current) return
      // The session ended elsewhere or its day passed: the key is useless, the next message opens a new chat.
      if (e instanceof ApiError && e.code === 'denied') { session.forget(); reset(guestErrorText('denied', '')); return }
      throw e
    }
  }
  /** After a command the timer reads the history anyway: a failed read must not make a delivered command look failed. */
  const settle = (c?: Chat) => poll(c).catch(e => setPollError(errorText(e)))
  const pollNow = usePolling(() => settle(), POLL_SECONDS, chat?.id, !!chat)

  useEffect(() => {
    const g = generation.current
    session.restore().then(back => {
      if (!back || g !== generation.current) return
      setChat(back.chat as Opened); setInfo('Переписка восстановлена.')
    }).catch(e => setError(errorText(e))).finally(() => setRestoring(false))
  }, [params.org, params.profile])

  /** A visitor command: true when it went through; a refusal is shown above the message box. */
  async function act(job: () => Promise<void>): Promise<boolean> {
    setBusy(true); setError('')
    try { await job(); return true } catch (e) { setError(errorText(e)); return false } finally { setBusy(false) }
  }
  async function command(c: Chat, body: Record<string, unknown>, eventId: string = crypto.randomUUID()) {
    const answer = await api<Record<string, unknown>>(root + '/chats/' + c.id, {...body, case_id: c.case_id, event_id: eventId}, c.token)
    if (answer.new_chat_required) {
      // The visitor ended this chat in another tab: nothing was recorded here.
      session.forget(); reset('')
      throw Error('Этот чат уже завершён. Отправьте сообщение ещё раз — откроется новый чат.')
    }
    return answer
  }
  async function open(): Promise<Chat> {
    generation.current++
    const c: Chat = await session.open()
    setChat(c); setInfo('')
    return c
  }
  async function send(text: string): Promise<boolean> {
    const problem = messageProblem(text)
    if (problem) { setError(problem); return false }
    const value = text.trim()
    return act(async () => {
      setSending({text: value, from: lastSeq(latest.current)})
      try {
        const c = chat ?? await open()
        await command(c, {action: 'message', text: value}, messageKey.key({chat: c.id, text: value}))
        messageKey.reset()
        await settle(c)
      } finally { setSending(null) }
    })
  }
  async function quote(fields: Record<string, string | number>): Promise<boolean> {
    if (!chat) return false
    return act(async () => {
      const outcome = quoteOutcome(await command(chat, {action: 'quote', fields}) as {offer?: Offer, reason?: string})
      if ('error' in outcome) throw Error(outcome.error)
      setQuoted(outcome.offer)
      await settle()
    })
  }
  async function accept(offer: Offer, contact: string): Promise<boolean> {
    if (!chat) return false
    return act(async () => {
      try { await command(chat, {action: 'accept', offer_id: offer.id, fields: {contact: contact.trim()}}) } catch (e) {
        if (e instanceof ApiError && e.code === 'offer_expired_or_replaced') setQuoted(null)
        throw e
      }
      setQuoted(null)
      await settle()
    })
  }
  async function handoff(): Promise<boolean> {
    if (!chat) return false
    return act(async () => { await command(chat, {action: 'handoff'}); await settle() })
  }
  async function end(): Promise<boolean> {
    if (!chat) return false
    return act(async () => {
      const ended = await session.end(chat)
      reset(ended ? 'Чат завершён. Новое сообщение откроет новый чат.' : 'Доступ к прежнему чату уже истёк. Новое сообщение откроет новый чат.')
    })
  }
  const offer = view?.offer ?? quoted
  const shown = view && offer && !view.offer ? {...view, offer} : view
  const choices = choicesOf(chat?.fields as FieldSpec[] | undefined)
  return {greeting, unavailable, chat, view: shown, messages, sending, busy, restoring, error: error || pollError, info, choices,
    remember: session.remember, setRemember: session.setRemember, send, quote, accept, handoff, end, refresh: pollNow}
}
