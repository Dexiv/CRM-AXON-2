import {systemText} from '../i18n/system'
import {useEffect, useRef} from 'react'
import {stickToBottom} from '../inboxRules'
import {bubbleOf, pendingShown} from './chatRules'
import {useChatCopy,uiTime} from './chatCopy'
import type {GuestMessage} from './chatRules'

type Props = {greeting: string, messages: GuestMessage[], sending: {text: string, from: number} | null, assistantLabel?:string}

/** The conversation as bubbles: the greeting first (shown by the page, not stored), then the history. New messages
 *  scroll into view while the reader is at the bottom; the log is announced politely to screen readers. */
export function ChatLog({greeting, messages, sending, assistantLabel}: Props) {
  const {t,locale}=useChatCopy()
  const box = useRef<HTMLOListElement>(null)
  const atBottom = useRef(true)
  const pending = sending && pendingShown(sending.text, messages, sending.from) ? sending.text : null
  useEffect(() => {
    const el = box.current
    if (el && atBottom.current) el.scrollTop = el.scrollHeight
  }, [messages.length, pending])
  return <ol className="wc-log" ref={box} role="log" aria-label={t('Переписка')} aria-live="polite" tabIndex={0}
    onScroll={e => { atBottom.current = stickToBottom(e.currentTarget) }}>
    <li className="wc-bubble assistant"><span className="wc-who">{assistantLabel??t('ИИ-ассистент')}</span><span className="wc-body">{greeting}</span></li>
    {messages.map(m => {
      const b = bubbleOf(m)
      return <li key={m.seq} className={'wc-bubble ' + b.kind}>
        {b.kind !== 'system' && <span className="wc-who">{t(b.label)}</span>}
        <span className="wc-body">{b.kind==='system'?systemText(m.body):m.body}</span>
        <time dateTime={m.created_at}>{uiTime(m.created_at,locale)}</time></li>
    })}
    {pending && <li className="wc-bubble guest pending"><span className="wc-who">{t('Вы')}</span><span className="wc-body">{pending}</span>
      <small>{t('отправляется…')}</small></li>}
  </ol>
}
