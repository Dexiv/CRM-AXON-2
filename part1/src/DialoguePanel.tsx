import {t as uiText} from './i18n/locale'
import {useEffect, useRef, useState} from 'react'
import {api, root} from './api'
import {focusSoon} from './focus'
import {collectionLabel} from './caseCard'
import {channelLabel, fullTime, modeBadge, requestReason} from './inboxRules'
import type {CaseBrief, InboxItem, Thread} from './inboxRules'
import {message} from './dialogueHooks'
import {DialogueRequest} from './DialogueRequest'
import {HandoffContext,useHandoffContext,handoffReason,handoffLabel} from './HandoffContext'
import type {DialogueForm} from './DialogueRequest'
import type {Facts, IntakeField, IntakeRecord} from './staffIntakeRules'
import type {Run} from './shared'

type Props = {item: InboxItem, thread: Thread | null, me: string, run: Run, note: (s: string) => void,
  openCase: (caseId:string,profile?:string)=>void, changed: () => void}

function FactList({facts, fields}: {facts: Facts, fields: IntakeField[]}) {
  const lines = Object.entries(facts)
  if (!lines.length) return <small>{uiText("Ассистент ещё не собрал данных.")}</small>
  const title = (k: string) => fields.find(f => f.id === k)?.title ?? k
  return <dl className="facts">{lines.map(([k, v]) => <div key={k} className="fact"><dt>{title(k)}</dt>
    <dd>{typeof v === 'boolean' ? (v ? uiText("да") : uiText("нет")) : String(v)}</dd></div>)}</dl>
}

/** One case of the conversation: collected facts, the staff request made from the dialogue and the way to its card. */
function CaseBlock({brief, stamp, run, note, openCase, changed}: {brief: CaseBrief, stamp: string, run: Run, note: (s: string) => void,
  openCase: (caseId:string,profile?:string)=>void, changed: () => void}) {
  const [form, setForm] = useState<DialogueForm | null>(null)
  const [error, setError] = useState('')
  const [open, setOpen] = useState(false)
  const [made, setMade] = useState<number | null>(null)
  const [draftInitial,setDraftInitial]=useState<Facts|undefined>()
  const handoff=useHandoffContext(brief.id,stamp)
  const opener = useRef<HTMLButtonElement>(null)
  const success = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    let alive = true
    api<DialogueForm>(root + '/part1/intake/' + brief.id + '/dialogue')
      .then(f => { if (alive) { setForm(f); setError('') } })
      .catch(e => { if (alive && !(e instanceof Error && e.name === 'AbortError')) setError(uiText("Данные заявки не загрузились: ") + message(e)) })
    return () => { alive = false }
  }, [brief.id, stamp])
  function close() { setOpen(false); setDraftInitial(undefined); focusSoon(() => opener.current) }
  function useDraft(facts:Facts){
    if(!form?.allowed||open)return
    const next={...form.facts,...facts}
    // An explicit request with unknown composition is not a new confirmation
    // of old adult/child fields. Let the operator check them before saving.
    if('guest_count' in facts&&facts.guest_count!==form.facts.guest_count){
      if(!('adults' in facts))delete next.adults
      if(!('children_ages' in facts))delete next.children_ages
    }
    setDraftInitial(next);setOpen(true)
  }
  function showHistory(){
    const seq=handoff.data?.message_seq
    const node=(seq&&document.getElementById('thread-message-'+seq))||document.getElementById('thread-title')
    node?.scrollIntoView({block:'center'});if(node instanceof HTMLElement)node.focus({preventScroll:true})
  }
  function done(record: IntakeRecord) {
    setOpen(false); setMade(brief.case_number)
    note(uiText("Заявка №") + brief.case_number + uiText(" оформлена из диалога и закреплена за вами."))
    setForm(f => f && {...f, allowed: false, reason: 'already_staff_intake', staff_record: record})
    changed()
    focusSoon(() => success.current)
  }
  const staff = form?.staff_record.staff ? form.staff_record : null
  return <section className="case-block stack-tight" aria-label={uiText("Заявка №") + brief.case_number}>
    <div className="spread"><h3>{uiText("Заявка №")}{brief.case_number}</h3><small>{collectionLabel(brief.stage??'')}{brief.request || staff ? uiText(" · оформлена") : ''}</small></div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {made !== null && <p ref={success} tabIndex={-1} className="status">{uiText("Заявка №")}{made}{uiText(" оформлена. В переписке появилась запись «Создана заявка №")}{made}».</p>}
    {form && (staff ? <><small>{uiText("Оформлена: ")}{staff.author ?? uiText("сотрудник")} · {fullTime(staff.created_at)}{uiText(" · источник «")}{staff.source_title==="Веб-чат"?handoffLabel("webSource"):staff.source_title}»</small>
      <FactList facts={staff.facts} fields={staff.fields}/></>
      : <><small>{uiText("Собрано ассистентом:")}</small><FactList facts={form.facts} fields={form.fields}/></>)}
    <HandoffContext data={handoff.data} error={handoff.error} onHistory={showHistory} onUse={form?.allowed&&!open?useDraft:undefined}/>
    {form && !form.allowed && form.reason && form.reason !== 'already_staff_intake' && <small>{handoffReason(form.reason)??requestReason(form.reason)}</small>}
    {form?.allowed && !open && <button type="button" ref={opener} className="primary"
      onClick={() => {setDraftInitial(undefined);setOpen(true)}}>{uiText("Оформить заявку из диалога")}</button>}
    {form && open && <DialogueRequest form={form} initialFacts={draftInitial} run={run} done={done} close={close}/>}
    <button type="button" onClick={() => openCase(brief.id)}>{uiText("Открыть карточку заявки №")}{brief.case_number}</button>
  </section>
}

/** Right column: the guest and the channel, the conversation's cases. Booking and guest requests live in the case card. */
export function DialoguePanel({item, thread, me, run, note, openCase, changed}: Props) {
  const view = thread ?? item
  const channel = channelLabel(view.channel)
  const stamp = thread ? [thread.mode, thread.last_seq, thread.closed_at, ...thread.cases.map(c => String(c.stage)+String(c.request))].join(':') : ''
  return <aside className="panel dialogue-panel" aria-label={uiText("Гость и заявки")}>
    <h2>{uiText("Гость и заявка")}</h2>
    <dl className="facts">
      <div className="fact"><dt>{uiText("Канал")}</dt><dd><span aria-hidden="true">{channel.icon} </span>{channel.title}</dd></div>
      <div className="fact"><dt>{uiText("Гость")}</dt><dd>{view.display_name}</dd></div>
      <div className="fact"><dt>{uiText("Первое сообщение")}</dt><dd>{fullTime(view.created_at)}</dd></div>
      <div className="fact"><dt>{uiText("Сейчас")}</dt><dd>{modeBadge(view, me)}</dd></div>
    </dl>
    {view.channel === 'telegram' && <small>{uiText("Telegram передаёт только числовой номер гостя: имя и контакт уточните в переписке.")}</small>}
    {thread ? thread.cases.map(c => <CaseBlock key={c.id} brief={c} stamp={stamp} run={run} note={note} openCase={id=>openCase(id,view.profile)} changed={changed}/>)
      : <small>{uiText("Заявки разговора видны тому, за кем закреплён диалог, и администратору.")}</small>}
    {thread && <small>{uiText("Бронь и запросы гостя после подачи — в карточке заявки.")}</small>}
  </aside>
}
