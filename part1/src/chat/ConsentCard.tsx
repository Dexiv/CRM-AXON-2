import {useEffect, useRef, useState} from 'react'
import type {Offer} from '../api'
import {focusSoon} from '../focus'
import {cardFrom, consentStep, contactProblem, offerExpired, quoteFields} from './chatRules'
import type {CardState, ChatProfile, ChatView} from './chatRules'

type Props = {code: ChatProfile, view: ChatView | null, choices: Record<string, string[]>, busy: boolean,
  quote: (fields: Record<string, string | number>) => Promise<boolean>, accept: (offer: Offer, contact: string) => Promise<boolean>}

const KINDS: Record<string, string> = {class: 'Занятие', membership: 'Абонемент'}

function CardFields({code, card, set, choices}: {code: ChatProfile, card: CardState, set: (c: CardState) => void, choices: Record<string, string[]>}) {
  const field = (key: keyof CardState) => ({value: card[key], onChange: (e: {target: {value: string}}) => set({...card, [key]: e.target.value})})
  const options = (id: string, fallback: string[], titles: Record<string, string> = {}) =>
    (choices[id] ?? fallback).map(v => <option key={v} value={v}>{titles[v] ?? v}</option>)
  if (code === 'hotel') return <>
    <div className="wc-row"><label>Заезд<input type="date" required {...field('start')}/></label>
      <label>Выезд<input type="date" required {...field('end')}/></label></div>
    <div className="wc-row"><label>Взрослых<input type="number" min={1} max={12} required {...field('count')}/></label>
      <label>Категория<select {...field('category')}>{options('category', ['Twin'])}</select></label></div>
    <label>Возраст детей<input maxLength={23} placeholder="none или возрасты через запятую" {...field('children')}/></label></>
  return <>
    <div className="wc-row"><label>Услуга<select {...field('service')}>{options('service', ['yoga'])}</select></label>
      <label>Вид услуги<select {...field('kind')}>{options('kind', ['class', 'membership'], KINDS)}</select></label></div>
    <div className="wc-row"><label>Участников<input type="number" min={1} max={8} required {...field('count')}/></label>
      {card.kind === 'class' && <label>Код занятия<input maxLength={64} required {...field('session')}/></label>}</div></>
}

/** The consent card: the visitor checks the facts the assistant collected, gets the core's quote and confirms it with
 *  a contact (`quote`, then `accept`). Only this makes a submitted request; it then waits in the sales queue. */
export function ConsentCard({code, view, choices, busy, quote, accept}: Props) {
  const step = consentStep(view)
  const [open, setOpen] = useState(false)
  const [card, setCard] = useState<CardState>(() => cardFrom(code, view?.fields ?? {}))
  const [contact, setContact] = useState('')
  const [problem, setProblem] = useState('')
  const [now, setNow] = useState(Date.now())
  const opener = useRef<HTMLButtonElement>(null)
  const form = useRef<HTMLFormElement>(null)
  const contactBox = useRef<HTMLInputElement>(null)
  const note = useRef<HTMLParagraphElement>(null)
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 15000); return () => clearInterval(t) }, [])
  const offer = view?.offer ?? null
  const calculating = step === 'calculate' || (step === 'offer' && open)

  function show() {
    setCard(cardFrom(code, view?.fields ?? {})); setProblem(''); setOpen(true)
    focusSoon(() => form.current?.querySelector<HTMLElement>('input, select'))
  }
  function hide() { setOpen(false); setProblem(''); focusSoon(() => opener.current) }
  async function calculate() {
    const built = quoteFields(code, card, choices)
    if ('error' in built) { setProblem(built.error); return }
    setProblem('')
    if (await quote(built.fields)) { setOpen(false); focusSoon(() => contactBox.current) }
  }
  async function confirm() {
    if (!offer) return
    const why = contactProblem(contact)
    setProblem(why ?? '')
    if (!why && await accept(offer, contact)) focusSoon(() => note.current)
  }

  // Always mounted, so screen readers announce the submission when the text appears.
  const submitted = <p ref={note} tabIndex={-1} className={step === 'submitted' ? 'wc-note wc-done' : 'wc-note'} role="status">
    {step === 'submitted' ? 'Заявка подана. Сотрудник свяжется с вами по указанному контакту. Можно продолжать писать в этот чат.' : ''}</p>
  return <>{submitted}{body()}</>

  function body() {
    if (step === 'none' || step === 'closed' || step === 'submitted') return null
    if (step === 'human') return <p className="wc-note">Диалог ведёт сотрудник: заявку он оформит вместе с вами.</p>
    if (calculating && !open) return <button type="button" ref={opener} className="wc-open" aria-expanded={false} onClick={show}>
    Рассчитать стоимость и оформить заявку</button>
    if (calculating) return <form ref={form} className="wc-card" aria-label="Расчёт заявки" noValidate
    onSubmit={e => { e.preventDefault(); void calculate() }} onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); hide() } }}>
    <b>Проверьте данные для расчёта</b>
    <CardFields code={code} card={card} set={setCard} choices={choices}/>
    {problem && <p className="inline-error" role="alert">{problem}</p>}
    <div className="wc-row"><button className="primary" disabled={busy}>Рассчитать</button>
      <button type="button" onClick={hide}>Свернуть</button></div>
    <small>Расчёт ни к чему не обязывает. Escape — свернуть.</small></form>
    if (!offer) return null
    const expired = offerExpired(offer, now)
    return <form className="wc-card" aria-label="Подтверждение заявки" noValidate onSubmit={e => { e.preventDefault(); void confirm() }}>
    <b>Расчёт: <span className="wc-total">{Number(offer.total).toLocaleString('ru-RU')} {offer.currency}</span></b>
    <small>{expired ? <span className="bad">Срок предложения истёк — пересчитайте.</span>
      : 'Предложение действует до ' + new Date(offer.expires_at).toLocaleTimeString('ru-RU', {hour: '2-digit', minute: '2-digit'}) + '.'}</small>
    <label>Телефон или почта для связи<input ref={contactBox} required maxLength={100} autoComplete="email" value={contact}
      aria-invalid={!!problem} onChange={e => { setContact(e.target.value); setProblem('') }}/></label>
    <small>Нажимая «Подтвердить заявку», вы передаёте эти данные для обработки заявки. Это не оплата и не бронь:
      сотрудник свяжется с вами и подтвердит детали.</small>
    {problem && <p className="inline-error" role="alert">{problem}</p>}
    <div className="wc-row"><button className="primary" disabled={busy || expired}>Подтвердить заявку</button>
      <button type="button" ref={opener} onClick={show}>Пересчитать</button></div></form>
  }
}
