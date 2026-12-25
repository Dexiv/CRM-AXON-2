import {useRef, useState, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Role} from './api'
import {focusSoon} from './focus'
import {channelLabel, composerState, MESSENGERS, replyProblem} from './inboxRules'
import type {InboxItem, Thread} from './inboxRules'
import {guarded, useEventKey} from './dialogueHooks'
import type {Run} from './shared'

/** taken: a hidden waiting dialogue was taken, so the page may read it now (it may also leave the current list filter). */
export type ComposerProps = {item: InboxItem, thread: Thread | null, me: string, role: Role, run: Run, refresh: () => void, changed: () => void,
  taken: () => void}

/** Escape or «Отмена» closes the confirmation and returns the focus to «Закрыть разговор». */
function CloseConfirm({confirm, cancel, moved}: {confirm: () => void, cancel: () => void, moved: boolean}) {
  const first = useRef<HTMLButtonElement>(null)
  useEffect(() => { focusSoon(() => first.current) }, [])
  return <div className="confirm" role="alertdialog" aria-labelledby="close-title" aria-describedby="close-text"
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); cancel() } }}>
    <b id="close-title">Закрыть разговор?</b>
    <small id="close-text">Разговор закроется для всех: гость больше не получит ответов из CRM, неотправленные ответы снимутся с отправки.
      Отменить закрытие нельзя. Escape — оставить разговор открытым.</small>
    {moved && <small className="bad" aria-live="polite">Пока открыто подтверждение, в разговоре появились новые сообщения: сервер не даст закрыть его,
      пока вы их не прочитаете. Нажмите «Отмена» и посмотрите переписку.</small>}
    <div className="row"><button type="button" ref={first} onClick={cancel}>Отмена</button>
      <button type="button" className="primary" onClick={confirm}>Закрыть разговор</button></div>
  </div>
}

function Reply({thread, send}: {thread: Thread, send: (text: string, caseId: string, sent: () => void) => void}) {
  const [text, setText] = useState('')
  const [problem, setProblem] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  const cases = [...thread.cases].sort((a, b) => b.case_number - a.case_number)
  const [caseId, setCaseId] = useState(cases[0]?.id ?? '')
  const channel = channelLabel(thread.channel).title
  const length = text.trim().length
  function submit() {
    const why = replyProblem(text, thread.reply_limit)
    setProblem(why ?? '')
    if (!why) send(text.trim(), caseId || cases[0]?.id, () => { setText(''); focusSoon(() => box.current) })
  }
  return <form className="composer stack-tight" aria-label="Ответ гостю" onSubmit={e => { e.preventDefault(); submit() }}>
    {cases.length > 1 && <label>Заявка, к которой относится ответ<select value={caseId} onChange={e => setCaseId(e.target.value)}>
      {cases.map(c => <option key={c.id} value={c.id}>№{c.case_number}</option>)}</select></label>}
    <label>Ответ гостю ({channel}, до {thread.reply_limit} символов)
      <textarea ref={box} value={text} maxLength={thread.reply_limit + 200} aria-invalid={!!problem}
        aria-describedby={problem ? 'reply-count reply-problem' : 'reply-count'}
        onChange={e => { setText(e.target.value); setProblem('') }}
        onKeyDown={e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); submit() } }}/></label>
    <div className="spread"><small id="reply-count" className={length > thread.reply_limit ? 'bad' : undefined}>
      {length} / {thread.reply_limit} · Ctrl+Enter — отправить</small>
      <button className="primary" disabled={!length}>Отправить</button></div>
    {problem && <p id="reply-problem" className="inline-error" role="alert">{problem}</p>}
  </form>
}

type Act = (job: () => Promise<void>) => void
type Command = (body: Record<string, unknown>) => Promise<void>

/** «Закрыть разговор»: the history the member saw when opening the confirmation is the one the core checks. */
function CloseControl({thread, act, command}: {thread: Thread, act: Act, command: Command}) {
  const [seenSeq, setSeenSeq] = useState<number | null>(null)
  const opener = useRef<HTMLButtonElement>(null)
  function cancel() { setSeenSeq(null); focusSoon(() => opener.current) }
  function confirm(expected: number) {
    setSeenSeq(null)
    act(async () => {
      try { await command({action: 'close', expected_seq: expected}) } catch (e) {
        if (e instanceof ApiError && e.code === 'stale_history') throw Error('В разговоре появились новые сообщения. Прочитайте их и закройте разговор снова.')
        throw e
      } finally { focusSoon(() => document.getElementById('thread-title')) }
    })
  }
  if (seenSeq === null) return <button type="button" ref={opener} onClick={() => setSeenSeq(thread.last_seq)}>Закрыть разговор</button>
  return <CloseConfirm cancel={cancel} confirm={() => confirm(seenSeq)}
    moved={thread.last_seq !== seenSeq}/>
}

/** The composer is locked until the dialogue is the member's: takeover (administrator), take (waiting), reply, close. */
export function DialogueComposer({item, thread, role, run, refresh, changed, taken}: ComposerProps) {
  const [error, setError] = useState('')
  const events = useEventKey()
  const act = guarded(run, setError)
  const chat = thread?.chat_id ?? item.chat_id
  const toThread = () => focusSoon(() => document.getElementById('thread-title'))
  const command: Command = async body => {
    await api(root + '/chats/' + chat, {...body, event_id: events.key([chat, body])})
    events.reset(); refresh(); changed()
  }
  const firstCase = (thread?.cases ?? item.cases).slice().sort((a, b) => a.case_number - b.case_number)[0]?.id
  const take = <button type="button" className="primary" onClick={() => act(async () => {
    await command({action: 'take', case_id: firstCase}); taken(); toThread()
  })}>Взять диалог</button>
  const takeover = () => act(async () => {
    await api(root + '/part1/inbox/' + chat + '/takeover', {event_id: events.key([chat, 'takeover'])})
    events.reset(); refresh(); changed(); toThread()
  })
  const problem = error && <p className="inline-error" role="alert">{error}</p>
  if (!thread) return <div className="composer-lock">{!item.openable && item.mode === 'waiting' && !item.closed_at && firstCase && take}{problem}</div>
  const state = composerState(thread)
  const send = (text: string, caseId: string, sent: () => void) =>
    act(async () => { await command({action: 'reply', text, case_id: caseId}); sent() })
  const closable = MESSENGERS.has(thread.channel) && !thread.closed_at && (role === 'admin' || thread.can_reply)
  return <div className="composer-lock stack-tight">
    {state.kind === 'takeover' && <><small>Пока диалог ведёт ИИ-ассистент, поле ответа закрыто. После перехвата ассистент остановится и отвечать будете вы.</small>
      <button type="button" className="primary" onClick={takeover}>Перехватить диалог</button></>}
    {state.kind === 'take' && <><small>Ассистент передал диалог сотруднику. Возьмите его, чтобы ответить гостю.</small>{take}</>}
    {state.kind === 'reply' && <Reply key={thread.chat_id} thread={thread} send={send}/>}
    {state.kind === 'none' && <small>{state.why}</small>}
    {problem}
    {closable && <CloseControl thread={thread} act={act} command={command}/>}
  </div>
}
