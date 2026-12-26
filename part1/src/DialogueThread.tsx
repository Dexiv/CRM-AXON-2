import {systemText} from './i18n/system'
import {t as uiText} from './i18n/locale'
import {useLayoutEffect, useRef, useState, useEffect} from 'react'
import {authorTitle, bubbleKind, channelLabel, deliveryText, DELIVERY_HINT, fullTime, MESSENGERS, modeBadge, stickToBottom} from './inboxRules'
import type {InboxItem, Thread, ThreadMessage} from './inboxRules'
import {DialogueComposer} from './DialogueComposer'
import type {ComposerProps} from './DialogueComposer'
import {message as errorText} from './dialogueHooks'
import type {Run} from './shared'
import type {Role} from './api'
import {focusSoon} from './focus'

type Props = {item: InboxItem, thread: Thread | null, error: string, me: string, role: Role, run: Run, older: () => Promise<void>,
  refresh: () => void, changed: () => void, taken: () => void}

function Bubble({m, messenger}: {m: ThreadMessage, messenger: boolean}) {
  const kind = bubbleKind(m)
  const delivery = messenger && kind !== 'guest' && kind !== 'system' ? deliveryText(m.delivery) : null
  if (kind === 'system') return <li id={"thread-message-"+m.seq} tabIndex={-1} className="bubble system"><span>— {systemText(m.body)} —</span>
    <time className="meta" dateTime={m.created_at}>{fullTime(m.created_at)}</time></li>
  return <li id={"thread-message-"+m.seq} tabIndex={-1} className={'bubble ' + kind + (m.greeting ? ' greeting' : '')}>
    <span className="who">{kind === 'assistant' && <span aria-hidden="true">🤖 </span>}{authorTitle(m)}</span>
    <span className="body">{m.body}</span>
    <span className="meta"><time dateTime={m.created_at}>{fullTime(m.created_at)}</time>{uiText(" · заявка №")}{m.case_number}
      {delivery && <span className={delivery.problem ? 'problem' : undefined}> · {delivery.text}</span>}</span>
    {delivery?.problem && <span className="meta problem">{uiText(DELIVERY_HINT)}</span>}
  </li>
}

/** Keeps the reader's place: follows new messages only at the bottom, keeps the offset when older history is prepended. */
function useScrollKeeper(messages: ThreadMessage[]) {
  const box = useRef<HTMLOListElement>(null)
  const stick = useRef(true)
  const first = useRef<number | null>(null)
  const height = useRef(0)
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const top = messages[0]?.seq ?? null
    if (first.current !== null && top !== null && top < first.current) el.scrollTop += el.scrollHeight - height.current
    else if (stick.current) el.scrollTop = el.scrollHeight
    first.current = top
    height.current = el.scrollHeight
  }, [messages])
  return {box, onScroll: () => { if (box.current) stick.current = stickToBottom(box.current) }}
}

/** A polite announcement of messages that arrive while the thread is open (not of the first page or older history). */
function useAnnouncement(messages: ThreadMessage[]) {
  const [text, setText] = useState('')
  const last = useRef<number | null>(null)
  useEffect(() => {
    const newest = messages[messages.length - 1]?.seq ?? null
    if (last.current !== null && newest !== null && newest > last.current) {
      const fresh = messages.filter(m => m.seq > last.current!)
      const shown = fresh[fresh.length - 1]
      setText((fresh.length > 1 ? `${uiText("Новых сообщений: ")}${fresh.length}${uiText(". Последнее — ")}` : uiText("Новое сообщение — ")) + authorTitle(shown) + ': ' + (bubbleKind(shown)==='system'?systemText(shown.body):shown.body).slice(0, 160))
    }
    if (newest !== null) last.current = Math.max(last.current ?? 0, newest)
  }, [messages])
  return text
}

/** Centre column: the conversation as bubbles, the assistant's «готовит ответ» status and the composer. */
export function DialogueThread({item, thread, error, me, role, run, older, refresh, changed, taken}: Props) {
  const messages = thread?.messages ?? []
  const {box, onScroll} = useScrollKeeper(messages)
  const announcement = useAnnouncement(messages)
  const [olderError, setOlderError] = useState('')
  const view = thread ?? item
  const channel = channelLabel(view.channel)
  const composer: ComposerProps = {item, thread, me, role, run, refresh, changed, taken}
  return <section className="panel dialogue-thread" aria-labelledby="thread-title">
    <div className="spread"><h2 id="thread-title" tabIndex={-1}><span aria-hidden="true">{channel.icon} </span>{view.display_name}</h2>
      <span className={'badge mode-' + (view.closed_at ? 'closed' : view.mode)}>{modeBadge(view, me)}</span></div>
    {view.profile&&<small className="operator-profile">{view.profile}</small>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {!item.openable && !thread && <p>{uiText("Содержимое скрыто: диалог не закреплён за вами. ")}{item.mode === 'waiting'
      ? uiText("Возьмите его, чтобы читать переписку и отвечать гостю.") : uiText("Его видит администратор и сотрудник, который ведёт диалог.")}</p>}
    {item.openable && !thread && !error && <p>{uiText("Загружаем переписку…")}</p>}
    {thread && <>
      {thread.more_before && <button type="button" onClick={() => { setOlderError(''); older().then(() => focusSoon(() => box.current), e => setOlderError(errorText(e))) }}>{uiText("Показать более ранние сообщения")}</button>}
      {olderError && <p className="inline-error" role="alert">{olderError}</p>}
      <ol className="thread" ref={box} onScroll={onScroll} tabIndex={0} aria-label={uiText("Переписка: ") + view.display_name}>
        {!messages.length && <li className="bubble system">{uiText("Сообщений пока нет.")}</li>}
        {messages.map(m => <Bubble key={m.seq} m={m} messenger={MESSENGERS.has(thread.channel)}/>)}
      </ol></>}
    <p className="typing" aria-live="polite">{view.interpreting ? uiText("Ассистент готовит ответ…") : ''}</p>
    <div className="sr-only" aria-live="polite">{announcement}</div>
    <DialogueComposer {...composer}/>
  </section>
}
