import {useEffect, useRef, useState} from 'react'
import {focusSoon} from '../focus'
import {ChatLog} from './ChatLog'
import {ConsentCard} from './ConsentCard'
import {MESSAGE_LIMIT, typingShown} from './chatRules'
import type {ChatParams} from './chatRules'
import {useWebChat} from './useWebChat'

const TITLES = {hotel: 'гостиницы', sport: 'спортклуба'}

/** «Завершить чат» with an inline confirmation: Escape or «Отмена» keeps the chat and returns the focus. */
function EndChat({end, busy}: {end: () => Promise<boolean>, busy: boolean}) {
  const [asking, setAsking] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const close = () => { setAsking(false); focusSoon(() => opener.current) }
  if (!asking) return <button type="button" ref={opener} className="wc-link" onClick={() => { setAsking(true); focusSoon(() => cancel.current) }}>Завершить чат</button>
  return <div className="wc-card" role="alertdialog" aria-labelledby="wc-end-title" aria-describedby="wc-end-text"
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}>
    <b id="wc-end-title">Завершить чат?</b>
    <small id="wc-end-text">Переписка закроется на этой странице, вернуться к ней будет нельзя. Поданная заявка не отменится.</small>
    <div className="wc-row"><button type="button" ref={cancel} onClick={close}>Отмена</button>
      <button type="button" className="primary" disabled={busy} onClick={() => { void end().then(ok => { if (ok) focusSoon(() => document.getElementById('wc-text')) }) }}>Завершить чат</button></div>
  </div>
}

function Composer({send, busy, remember, setRemember, fresh}: {send: (text: string) => Promise<boolean>, busy: boolean,
    remember: boolean, setRemember: (v: boolean) => void, fresh: boolean}) {
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  async function submit() {
    if (busy) return
    const sent = text
    // The box stays editable while the assistant answers: only the text that was sent is cleared.
    if (await send(sent)) setText(now => now === sent ? '' : now)
    focusSoon(() => box.current)
  }
  return <form className="wc-composer" aria-label="Новое сообщение" onSubmit={e => { e.preventDefault(); void submit() }}>
    <label htmlFor="wc-text" className="sr-only">Сообщение</label>
    <textarea id="wc-text" ref={box} rows={2} maxLength={MESSAGE_LIMIT} value={text} placeholder="Напишите сообщение…"
      aria-describedby="wc-hint" onChange={e => setText(e.target.value)}
      onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit() } }}/>
    <button className="primary" disabled={busy || !text.trim()} aria-label="Отправить сообщение">Отправить</button>
    <small id="wc-hint">Enter — отправить, Shift+Enter — новая строка.</small>
    {fresh && <label className="wc-remember"><input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)}/>
      Запомнить чат в этом браузере (до суток), чтобы вернуться к нему после закрытия вкладки</label>}
  </form>
}

/** The website visitor's chat (plan of the channels, 2.3): the AI assistant answers, staff may take over and reply,
 *  the visitor confirms a request with the consent card. */
export function WebChat({params}: {params: ChatParams}) {
  const chat = useWebChat(params)
  const typing = typingShown(!!chat.sending, chat.view)
  useEffect(() => { document.title = 'Онлайн-чат ' + TITLES[params.profile] }, [params.profile])
  if (chat.unavailable) return <main className="wc-page"><h1>Онлайн-чат</h1><p role="alert" className="inline-error">{chat.unavailable}</p></main>
  return <main className="wc-page">
    <header className="wc-head"><h1>Онлайн-чат {TITLES[params.profile]}</h1>
      <p className="wc-ai">Вам отвечает ИИ-ассистент. Он может ошибаться; в любой момент можно позвать сотрудника.
        Не сообщайте в чате платёжные данные.</p></header>
    {chat.info && <p role="status" className="wc-info">{chat.info}</p>}
    {chat.greeting === null ? <p className="wc-note" role="status">Загружаем чат…</p>
      : <ChatLog greeting={chat.greeting} messages={chat.messages} sending={chat.sending}/>}
    <p className="wc-typing" role="status">{typing ? 'Ассистент печатает…' : ''}</p>
    <ConsentCard key={chat.chat?.id ?? 'none'} code={params.profile} view={chat.view} choices={chat.choices} busy={chat.busy}
      quote={chat.quote} accept={chat.accept}/>
    {chat.error && <p role="alert" className="inline-error">{chat.error}</p>}
    <Composer send={chat.send} busy={chat.busy || chat.restoring || chat.greeting === null} remember={chat.remember} setRemember={chat.setRemember} fresh={!chat.chat}/>
    {chat.chat && <div className="wc-actions">
      {chat.view?.mode === 'auto' && !chat.view.closed_at && <button type="button" className="wc-link" disabled={chat.busy}
        onClick={() => { void chat.handoff() }}>Позвать сотрудника</button>}
      <EndChat end={chat.end} busy={chat.busy}/></div>}
  </main>
}
