import {useEffect, useRef, useState} from 'react'
import {focusSoon} from '../focus'
import {ChatLog} from './ChatLog'
import {GuestAvailability} from '../availability/GuestAvailability'
import {ChatIcon} from './ChatIcon'
import {ConsentCard} from './ConsentCard'
import {GuestGuide, GuideSearch} from './GuestGuidePanel'
import {MESSAGE_LIMIT, typingShown} from './chatRules'
import type {ChatParams, ChatProfile} from './chatRules'
import {promptsFor} from './propertyGuide'
import {useWebChat} from './useWebChat'
import {useChatCopy} from './chatCopy'
import {setLocale} from '../i18n/locale'
import {AvailabilityLanguage} from '../availability/Language'
import {quoteDraft,recoveryText} from '../availability/quoteRecovery'
import type {HotelFacts,DraftPreference} from '../availability/quoteRecovery'

const TITLES = {hotel: 'гостиницы', sport: 'спортклуба'}

/** Escape or «Отмена» keeps the chat and returns the focus. */
function EndChat({end, busy}: {end: () => Promise<boolean>, busy: boolean}) {
  const {t}=useChatCopy()
  const [asking, setAsking] = useState(false)
  const opener = useRef<HTMLButtonElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const close = () => { setAsking(false); focusSoon(() => opener.current) }
  if (!asking) return <button type="button" ref={opener} className="wc-link" onClick={() => { setAsking(true); focusSoon(() => cancel.current) }}>{t('Завершить чат')}</button>
  return <div className="wc-card wc-end" role="alertdialog" aria-labelledby="wc-end-title" aria-describedby="wc-end-text"
    onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}>
    <strong id="wc-end-title">{t('Завершить чат?')}</strong>
    <small id="wc-end-text">{t('Переписка закроется на этой странице, вернуться к ней будет нельзя. Поданная заявка не отменится.')}</small>
    <div className="wc-row"><button type="button" ref={cancel} onClick={close}>{t('Отмена')}</button>
      <button type="button" className="primary" disabled={busy} onClick={() => { void end().then(ok => { if (ok) focusSoon(() => document.getElementById('wc-text')) }) }}>{t('Завершить чат')}</button></div>
  </div>
}

function Composer({send, busy, remember, setRemember, fresh, profile, hasHotelGuide,draft}: {draft?:{id:number,text:string};send: (text: string) => Promise<boolean>, busy: boolean,
    remember: boolean, setRemember: (v: boolean) => void, fresh: boolean, profile: ChatProfile, hasHotelGuide: boolean}) {
  const {t}=useChatCopy()
  const [text, setText] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  const sending = useRef(false)
  const appliedDraft=useRef<number|undefined>(undefined)
  useEffect(()=>{if(!draft||appliedDraft.current===draft.id)return;appliedDraft.current=draft.id;setText(old=>old.trim()?old+'\n'+draft.text:draft.text);focusSoon(()=>box.current)},[draft])
  async function submit() {
    if (busy || sending.current || !text.trim()) return
    const sent = text
    sending.current = true
    try {
      // Do not lose an edit made while the previous message was being delivered.
      if (await send(sent)) setText(now => now === sent ? '' : now)
    } finally { sending.current = false }
    if (document.activeElement === box.current || document.activeElement?.id === 'wc-send' || document.activeElement === document.body)
      focusSoon(() => box.current)
  }
  return <form className="wc-composer" aria-label={t('Новое сообщение')} onSubmit={e => { e.preventDefault(); void submit() }}>
    {fresh && !text && <div className="wc-prompts" role="group" aria-label={t('Подставить вопрос без отправки')}>
      {promptsFor(profile, hasHotelGuide).map(([title, draft]) => <button key={title} type="button" disabled={busy}
        title={t('Подставить вопрос, не отправляя')} onClick={() => {setText(t(draft)); focusSoon(() => box.current)}}>{t(title)}<ChatIcon name="plus" size={13}/></button>)}
    </div>}
    <div className="wc-input-row">
      <label htmlFor="wc-text" className="sr-only">{t('Сообщение')}</label>
      <textarea id="wc-text" ref={box} rows={2} maxLength={MESSAGE_LIMIT} value={text} placeholder={t('Напишите сообщение…')}
        aria-describedby="wc-hint" onChange={e => setText(e.target.value)}
        onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit() } }}/>
      <button id="wc-send" className="primary wc-send" disabled={busy || !text.trim()} aria-label={t('Отправить сообщение')}><ChatIcon name="send"/><span>{t('Отправить')}</span></button>
    </div>
    <div className="wc-hints"><small id="wc-hint">{t('Enter — отправить · Shift+Enter — перенос строки')}</small>
      {text.length >= MESSAGE_LIMIT - 500 && <small className="wc-count">{text.length} / {MESSAGE_LIMIT}</small>}</div>
    {fresh && <label className="wc-remember"><input type="checkbox" disabled={busy} checked={remember} onChange={e => setRemember(e.target.checked)}/>
      <span>{t('Запомнить чат в этом браузере')} <small>{t('Можно вернуться после закрытия вкладки в течение суток.')}</small></span></label>}
  </form>
}

export function ChatProblem({message, retry}: {message: string, retry?: () => void}) {
  const {t,locale}=useChatCopy()
  return <main className="wc-problem"><AvailabilityLanguage global locale={locale} onChange={setLocale}/><div className="wc-symbol"><ChatIcon name="chat" size={26}/></div>
    <h1>{t('Онлайн-чат')}</h1><p role="alert" className="inline-error">{t(message)}</p>
    {retry && <button type="button" onClick={retry}><ChatIcon name="retry" size={16}/> {t('Повторить загрузку')}</button>}</main>
}

/** Guests submit a request by reviewing their calculated offer, never by selecting a topic. */
export function WebChat({params}: {params: ChatParams}) {
  const {t,locale}=useChatCopy()
  const chat = useWebChat(params)
  const guide = chat.property
  const [composerEpoch, setComposerEpoch] = useState(0)
  const [draft,setDraft]=useState<{id:number,text:string}|undefined>(()=>{const fragment=location.hash;if(!fragment.startsWith('#draft='))return undefined;try{const text=decodeURIComponent(fragment.slice(7)).trim();return text&&text.length<=800?{id:1,text}:undefined}catch{return undefined}})
  const [openLocal,setOpenLocal]=useState(0)
  useEffect(()=>{if(location.hash.startsWith('#draft='))history.replaceState(history.state,'',location.pathname+location.search)},[])
  function ask(f:HotelFacts,p:DraftPreference){setDraft(old=>({id:(old?.id??0)+1,text:quoteDraft(f,locale,p)}))}
  const typing = typingShown(!!chat.sending, chat.view)
  const demo = guide?.scope === 'demo'
  const guideOnly = chat.chatMode === 'guide-only' || guide?.chatMode === 'guide-only'
  const configured = chat.provider==='configured'
  const gemini = configured && chat.providerName==='gemini'
  const stateLabel = chat.view?.closed_at ? t('Чат закрыт') : chat.view?.mode === 'human' ? t('Отвечает сотрудник')
    : chat.view?.mode === 'waiting' ? t('Ожидание сотрудника') : configured ? (gemini?t('Gemini настроен'):t('ИИ-ассистент'))
    : chat.provider==='unavailable' ? t('Справочник и сотрудник') : t('Настройка модели неизвестна')
  const title=guideOnly?t('Справочная для гостей'):locale==='ru'?'Онлайн-чат '+TITLES[params.profile]:t('Онлайн-чат')+' · '+t(TITLES[params.profile])
  useEffect(() => { document.title = title + (guide ? ' · ' + guide.name : '') }, [title, guide])
  if (chat.unavailable) return <ChatProblem message={chat.unavailable} retry={chat.retryGreeting}/>
  if (chat.greeting === null) return <main className="wc-problem"><AvailabilityLanguage global locale={locale} onChange={setLocale}/><div className="wc-symbol"><ChatIcon name="book"/></div>
    <h1>{t('Гостевой сервис')}</h1><p role="status">{t('Загружаем информацию…')}</p></main>
  return <div className={'wc-site' + (guide ? ' wc-branded' : '')}>
    <a className="wc-skip" href="#wc-conversation">{guideOnly ? t('Перейти к справочнику') : t('Перейти к чату')}</a>
    <header className="wc-bar"><div className="wc-bar-inner">
      <div className="wc-identity"><span className="wc-symbol"><ChatIcon name={guide ? 'mountain' : 'chat'} size={25}/></span>
        <div><strong>{guide?.name ?? t('Гостевой сервис')}</strong><small>{guideOnly ? t('Путеводитель гостя') : guide ? t('Путеводитель и чат') : t('Онлайн-помощь')}</small></div>
      </div>
      <div className="wc-bar-controls"><AvailabilityLanguage global locale={locale} onChange={setLocale}/>{guide && <a href="#wc-guide" className="wc-guide-jump"><ChatIcon name="book" size={16}/><span>{guideOnly ? t('Контакты отеля') : t('Справочник гостя')}</span></a>}</div>
    </div></header>
    <main className={'wc-layout' + (guide ? ' with-guide' : '')}>
      <section className="wc-conversation" id="wc-conversation" aria-labelledby="wc-chat-title" tabIndex={-1}>
        <div className="wc-intro"><div className="wc-eyebrow">{t('Гостевой сервис')}</div>
          <h1 id="wc-chat-title">{title}</h1>
          <p className="wc-ai">{guideOnly ? t('Справочник работает без ИИ. Свободный диалог с моделью в этом режиме отключён.')
            : gemini ? t('Свободный диалог с Gemini настроен. Доступность модели не проверена в реальном времени; при сбое можно позвать сотрудника.') : configured ? t('Вам отвечает ИИ-ассистент. Можно позвать сотрудника. Не отправляйте платёжные данные.') : chat.provider==='unavailable' ? t('Модель не настроена или недоступна для этой организации. Чат принимает сообщения, проверяет справочник и наличие; сложные запросы передаются сотруднику. Не отправляйте платёжные данные.') : t('Настройка модели неизвестна')}</p>
        </div>
        {demo && <div className="wc-demo"><ChatIcon name="shield" size={19}/><div><strong>{t('Учебная демонстрация')}</strong>
          <p>{guideOnly ? t('Здесь собраны сведения с официального сайта. Бронирование и отправка заявок в отель недоступны.')
            : t('Справочник основан на сайте отеля. Цены и наличие в чате тестовые, заявка не создаёт реальную бронь.')}</p></div></div>}
        {guideOnly&&demo&&params.profile==='hotel'&&<div className="wc-local-cta"><p>{recoveryText(locale,'localHelp')}</p><button type="button" className="primary" onClick={()=>setOpenLocal(n=>n+1)}>{recoveryText(locale,'localQuestion')}</button></div>}
        {demo && params.profile==='hotel' && <GuestAvailability org={params.org} openQuestion={guideOnly?openLocal:0} initialDraft={guideOnly?draft?.text:undefined} onHandoff={!guideOnly&&chat.chat&&chat.view?.mode==='auto'&&!chat.view.closed_at?chat.handoff:undefined}/>}
        {guideOnly ? (guide ? <GuideSearch guide={guide}/> : null) : <div className="wc-thread">
          <div className="wc-thread-head"><strong><ChatIcon name="chat" size={17}/> {t('Диалог')}</strong><span className="wc-badge">{stateLabel}</span></div>
          {chat.info && <p role="status" className="wc-info">{t(chat.info)}</p>}
          <ChatLog greeting={chat.greetings?.[locale]??chat.greeting} messages={chat.messages} sending={chat.sending} assistantLabel={configured?t('ИИ-ассистент'):t('Справочник и сотрудник')}/>
          <p className="wc-typing" role="status">{typing ? t('Ассистент печатает…') : ''}</p>
          <ConsentCard key={chat.chat?.id ?? 'none'} code={params.profile} demo={demo} view={chat.view} choices={chat.choices} busy={chat.busy}
            org={params.org} quote={chat.quote} quoteIssue={chat.quoteIssue} quoteMeta={chat.quoteMeta} standardOfferId={chat.standardOfferId} clearQuoteIssue={chat.clearQuoteIssue} onAsk={ask} accept={chat.accept}/>
          {chat.error && <p role="alert" className="inline-error">{t(chat.error)}</p>}
          <Composer key={composerEpoch} send={chat.send} busy={chat.busy || chat.restoring || chat.greeting === null}
            draft={draft} remember={chat.remember} setRemember={chat.setRemember} fresh={!chat.chat} profile={params.profile} hasHotelGuide={!!guide}/>
          {chat.chat && <div className="wc-actions">
            {chat.view?.mode === 'auto' && !chat.view.closed_at && <button type="button" className="wc-link" disabled={chat.busy}
              onClick={() => { void chat.handoff() }}>{t('Позвать сотрудника')}</button>}
            <EndChat end={async () => {
              const ended = await chat.end()
              // Start clean on a shared device, including any text that was typed but never sent.
              if (ended) {setDraft(undefined);setComposerEpoch(n => n+1)}
              return ended
            }} busy={chat.busy}/></div>}
        </div>}
      </section>
      {guide && <GuestGuide guide={guide} showTopics={!guideOnly}/>}
    </main>
  </div>
}
