import {useEffect, useRef, useState} from 'react'
import {useChatCopy,chatFormats,uiTime} from './chatCopy'
import type {Offer} from '../api'
import {focusSoon} from '../focus'
import {QuoteGuidance} from '../availability/QuoteGuidance'
import {allowsAccept,allowsQuote,categoryMap,recoveryText,scopedFacts,verifiedPolicy} from '../availability/quoteRecovery'
import type {HotelFacts,QuoteResponse,DraftPreference,RatePreference} from '../availability/quoteRecovery'
import type {Alternative} from '../availability/rules'
import {cardFrom, consentStep, contactProblem, offerExpired, quoteFields} from './chatRules'
import type {CardState, ChatProfile, ChatView} from './chatRules'

type Props = {code: ChatProfile, demo?: boolean, view: ChatView | null, choices: Record<string, string[]>, busy: boolean,
  org:string; quoteIssue?:QuoteResponse|null; quoteMeta?:QuoteResponse|null;standardOfferId?:string; clearQuoteIssue:()=>void; onAsk:(f:HotelFacts,p:DraftPreference)=>void;
 quote: (fields: Record<string, string | number>,rateId?:string) => Promise<boolean>, accept: (offer: Offer, contact: string) => Promise<boolean>}

const basicQuoteGuard:QuoteResponse={reason:'standard_rate_unavailable'}
const KINDS: Record<string, string> = {class: 'Занятие', membership: 'Абонемент'}

function CardFields({code, card, set, choices}: {code: ChatProfile, card: CardState, set: (c: CardState) => void, choices: Record<string, string[]>}) {
  const {t}=useChatCopy()
  const field = (key: keyof CardState) => ({value: key === 'children' && card[key] === 'none' ? '' : card[key], onChange: (e: {target: {value: string}}) => set({...card, [key]: e.target.value})})
  const options = (id: string, fallback: string[], titles: Record<string, string> = {}) =>
    (choices[id] ?? fallback).map(v => <option key={v} value={v}>{titles[v]?t(titles[v]):v}</option>)
  if (code === 'hotel') return <>
    <div className="wc-row"><label>{t('Заезд')}<input type="date" required {...field('start')}/></label>
      <label>{t('Выезд')}<input type="date" required {...field('end')}/></label></div>
    <div className="wc-row"><label>{t('Взрослых')}<input type="number" min={1} max={12} required {...field('count')}/></label>
      <label>{t('Категория')}<select {...field('category')}>{options('category', ['Twin'])}</select></label></div>
    <label>{t('Возраст детей')}<input maxLength={23} placeholder={t('Без детей — оставьте пустым')} {...field('children')}/></label></>
  return <>
    <div className="wc-row"><label>{t('Услуга')}<select {...field('service')}>{options('service', ['yoga'])}</select></label>
      <label>{t('Вид услуги')}<select {...field('kind')}>{options('kind', ['class', 'membership'], KINDS)}</select></label></div>
    <div className="wc-row"><label>{t('Участников')}<input type="number" min={1} max={8} required {...field('count')}/></label>
      {card.kind === 'class' && <label>{t('Код занятия')}<input maxLength={64} required {...field('session')}/></label>}</div></>
}

/** The consent card: the visitor checks the facts the assistant collected, gets the core's quote and confirms it with
 *  a contact (`quote`, then `accept`). Only this makes a submitted request; it then waits in the sales queue. */
export function ConsentCard({code, demo=false, org, view, choices, busy, quote, quoteIssue,quoteMeta,standardOfferId,clearQuoteIssue,onAsk,accept}: Props) {
  const {t,locale}=useChatCopy()
  const rt=(key:Parameters<typeof recoveryText>[1])=>recoveryText(locale,key)
  const [preference,setPreference]=useState<RatePreference>('any')
  useEffect(()=>{if(quoteIssue?.rate_preference==='standard'||quoteMeta?.rate_preference==='standard')setPreference('standard')},[quoteIssue,quoteMeta])
  const guidanceIssue=quoteIssue??(preference==='standard'?basicQuoteGuard:null)
  const offerGuidance=quoteMeta??basicQuoteGuard
  const originalStep=consentStep(view)
  const step = quoteIssue&&originalStep==='offer'?'calculate':originalStep
  const [open, setOpen] = useState(false)
  const attempted=useRef(false)
  const [card, setCard] = useState<CardState>(() => cardFrom(code, view?.fields ?? {}))
  const [contact, setContact] = useState('')
  const [problem, setProblem] = useState('')
  const [now, setNow] = useState(Date.now())
  const opener = useRef<HTMLButtonElement>(null)
  const form = useRef<HTMLFormElement>(null)
  const contactBox = useRef<HTMLInputElement>(null)
  const note = useRef<HTMLParagraphElement>(null)
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 15000); return () => clearInterval(t) }, [])
  const offer = quoteIssue?null:view?.offer ?? null
  const calculating = step === 'calculate' || (step === 'offer' && open)
  const built=quoteFields(code,card,choices)
  const facts=code==='hotel'&&'fields' in built?scopedFacts(built.fields):null

  function show() {
    if(!attempted.current)setCard(cardFrom(code,view?.fields??{}));setProblem('');setOpen(true)
    focusSoon(() => form.current?.querySelector<HTMLElement>('input, select'))
  }
  function hide() { setOpen(false); setProblem(''); focusSoon(() => opener.current) }
  async function calculate(rateId?:string) {
    if(!allowsQuote(preference,rateId))return
    const built = quoteFields(code, card, choices)
    if ('error' in built) { setProblem(built.error); return }
    setProblem('');attempted.current=true
    if (await quote(built.fields,rateId)) { attempted.current=false;setOpen(false); focusSoon(() => contactBox.current) }
  }
  async function confirm() {
    if (!offer||!allowsAccept(preference,offer,standardOfferId)) return
    const why = contactProblem(contact)
    setProblem(why ?? '')
    if (!why && await accept(offer, contact)) focusSoon(() => note.current)
  }

  // Always mounted, so screen readers announce the submission when the text appears.
  const submitted = <p ref={note} tabIndex={-1} className={step === 'submitted' ? 'wc-note wc-done' : 'wc-note'} role="status">
    {step === 'submitted' ? (demo ? t('Заявка подана. Это запись учебного стенда, а не бронь в отеле.') : t('Заявка подана. Сотрудник свяжется с вами по указанному контакту. Можно продолжать писать в этот чат.')) : ''}</p>
  return <>{submitted}{body()}</>

  function body() {
    if (step === 'none' || step === 'closed' || step === 'submitted') return null
    if (step === 'human') return <p className="wc-note">{t('Диалог ведёт сотрудник: заявку он оформит вместе с вами.')}</p>
    if (calculating && !open) return <button type="button" ref={opener} className="wc-open" aria-expanded={false} onClick={show}>
    {t('Рассчитать стоимость и оформить заявку')}</button>
    if (calculating) return <form ref={form} className="wc-card" aria-label={t('Расчёт заявки')} noValidate
    onSubmit={e => { e.preventDefault(); void calculate() }} onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); hide() } }}>
    <b>{t('Проверьте данные для расчёта')}</b>
    <CardFields code={code} card={card} set={value=>{setCard(value);clearQuoteIssue();setProblem('')}} choices={choices}/>
    {guidanceIssue&&<QuoteGuidance key={JSON.stringify(guidanceIssue)} reply={guidanceIssue} facts={facts} demo={demo} org={org} busy={busy} preference={preference} onPreference={setPreference} onAsk={onAsk} onRate={id=>void calculate(id)} onChoose={(a:Alternative,p:RatePreference)=>{if(p==='standard'&&facts){onAsk({...facts,category:a.label},'standard');return}const name=(choices.category??[]).find(c=>categoryMap[c]===a.category);if(name){setCard(c=>({...c,category:name}));clearQuoteIssue()}else if(facts)onAsk({...facts,category:a.label},p)}}/>}
    {problem && <p className="inline-error" role="alert">{t(problem)}</p>}
    {!allowsQuote(preference)&&<p role="status">{rt('guardedCalculate')}</p>}
    <div className="wc-row"><button className="primary" disabled={busy||!allowsQuote(preference)}>{t('Рассчитать')}</button>
      <button type="button" onClick={hide}>{t('Свернуть')}</button></div>
    <small>{t('Расчёт ни к чему не обязывает. Escape — свернуть.')}</small></form>
    if (!offer) return null
    const expired = offerExpired(offer, now)
    return <form className="wc-card" aria-label={t('Подтверждение заявки')} noValidate onSubmit={e => { e.preventDefault(); void confirm() }}>
    <b>{t('Расчёт: ')}<span className="wc-total">{Number(offer.total).toLocaleString(chatFormats[locale])} {offer.currency}</span></b>
    <small>{expired ? <span className="bad">{t('Срок предложения истёк — пересчитайте.')}</span>
      : t('Предложение действует до ') + uiTime(offer.expires_at,locale) + '.'}</small>
    {(preference==='standard'||(quoteMeta&&demo&&verifiedPolicy(quoteMeta,demo)==='optional'))&&<QuoteGuidance key={JSON.stringify(offerGuidance)} reply={offerGuidance} facts={facts} demo={demo} org={org} busy={busy} preference={preference} onPreference={setPreference} onAsk={onAsk} onRate={id=>void calculate(id)}/>}
    <label>{t('Телефон или почта для связи')}<input ref={contactBox} required maxLength={100} autoComplete="email" value={contact}
      aria-invalid={!!problem} onChange={e => { setContact(e.target.value); setProblem('') }}/></label>
    <small>{t('Нажимая «Подтвердить заявку», вы передаёте эти данные для обработки заявки. Это не оплата и не бронь:')}
      {demo ? t('на стенде используются тестовые цены и наличие. Укажите учебный контакт.') : t('сотрудник свяжется с вами и подтвердит детали.')}</small>
    {problem && <p className="inline-error" role="alert">{t(problem)}</p>}
    {!allowsAccept(preference,offer,standardOfferId)&&<p role="status">{rt('guardedAccept')}</p>}
    <div className="wc-row"><button className="primary" disabled={busy || expired||!allowsAccept(preference,offer,standardOfferId)}>{t('Подтвердить заявку')}</button>
      <button type="button" ref={opener} onClick={show}>{t('Пересчитать')}</button></div></form>
  }
}
