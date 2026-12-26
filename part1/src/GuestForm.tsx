import {t as uiText,formatLocale as uiFormatLocale,useLocale} from './i18n/locale'
import {QuoteGuidance} from './availability/QuoteGuidance'
import {allowsAccept,allowsQuote,categoryMap,quoteDraft,recoveryText,scopedFacts,verifiedPolicy} from './availability/quoteRecovery'
import type {QuoteResponse,HotelFacts,DraftPreference,RatePreference} from './availability/quoteRecovery'
import type {Alternative} from './availability/rules'
import {STAND} from './build'
import './availability/availability.css'
import {useState,useEffect} from 'react'
import {api,ApiError,root} from './api'
import type {Guest,Offer,Profile} from './api'
import type {Props,Tab} from './shared'
import {GuestAftercare} from './GuestAftercare'
import {useGuestSession} from './useGuestSession'
import {formOf, phaseOf} from './guestSession'

const basicQuoteGuard:QuoteResponse={reason:'standard_rate_unavailable'}
export function GuestForm({run,fetch=run,code,go,arrival}:Props&{go:(tab:Tab)=>void,arrival:string}){
 const [chat,setChat]=useState<Guest>()
 const [offer,setOffer]=useState<Offer>()
 const [phase,setPhase]=useState<'start'|'offered'|'submitted'|'waiting'>('start')
 const [count,setCount]=useState(2)
 const [start,from]=useState(arrival)
 const [end,to]=useState(new Date(Date.parse(arrival)+172800000).toISOString().slice(0,10))
 const [kind,setKind]=useState('class')
 const [contact,setContact]=useState('guest@example.invalid')
 const [category,setCategory]=useState('Twin')
 const [children,setChildren]=useState('none')
 const [service,setService]=useState('yoga')
 const [session,setSession]=useState('slot-1')
 const [choices,setChoices]=useState<Record<string,string[]>>({})
 const [now,setNow]=useState(Date.now())
 const [quoted,setQuoted]=useState<object>()
 const [mode,setMode]=useState('auto')
 const [info,setInfo]=useState('')
 const [quoteFailure,setQuoteFailure]=useState<QuoteResponse|null>(null)
 const [quoteMeta,setQuoteMeta]=useState<QuoteResponse|null>(null)
 const [askDraft,setAskDraft]=useState('')
 const [preference,setPreference]=useState<RatePreference>('any')
 const [approvedStandardOffer,setApprovedStandardOffer]=useState<string>()
 const guidanceIssue=quoteFailure??(preference==='standard'?basicQuoteGuard:null)
 const offerGuidance=quoteMeta??basicQuoteGuard
 const locale=useLocale(),org=root.slice('/api/'.length),demo=STAND&&org==='nomad-lab' && code==='hotel'
 const rt=(k:Parameters<typeof recoveryText>[1])=>recoveryText(locale,k)
 const guestSession=useGuestSession(code)
 // Values come from the profile's public fields, not from the code.
 useEffect(()=>{fetch(async()=>{const p=await api<Profile>(root+'/profiles/'+code)
  setChoices(Object.fromEntries(p.public_fields.filter(f=>f.values).map(f=>[f.id,f.values!])))
  const back=await guestSession.restore()
  if(back)restoreDraft(back)})},[code])
 useEffect(()=>{const t=setInterval(()=>setNow(Date.now()),15000);return()=>clearInterval(t)},[])
 const expired=!!offer&&now>Date.parse(offer.expires_at)
 const hotel=code==='hotel'
 async function send<T>(c:Guest,command:object){
   return api<T>(root+'/chats/'+c.id,{...command,case_id:c.case_id,event_id:crypto.randomUUID()},c.token)
 }
 const facts=hotel?scopedFacts({category,adults:count,rooms:1,children_ages:children.trim()||'none',check_in:start,check_out:end}):null
 function changed(){setQuoteFailure(null);setQuoteMeta(null);setApprovedStandardOffer(undefined)}
 function ask(f:HotelFacts,p:DraftPreference){setAskDraft(old=>old.trim()?old+'\n'+quoteDraft(f,locale,p):quoteDraft(f,locale,p))}
 function choose(a:Alternative,p:RatePreference){if(p==='standard'&&facts){ask({...facts,category:a.label},'standard');return}const name=(choices.category??[]).find(c=>categoryMap[c]===a.category);if(name){setCategory(name);changed();setPhase('start')}else if(facts)ask({...facts,category:a.label},p)}
 async function calculate(rateId?:string){
    if(!allowsQuote(preference,rateId))return
    setApprovedStandardOffer(undefined)
    if(hotel&&start>=end)throw Error(uiText("Дата выезда должна быть позже даты заезда."))
    const c=chat||await guestSession.open()
    setChat(c);setQuoteFailure(null);setQuoteMeta(null)
    const fields=hotel?{category,adults:count,rooms:1,children_ages:children.trim()||'none',check_in:start,check_out:end}:
      {kind,participants:count,service,...(kind==='class'?{session_id:session.trim()}:{})}
    setQuoted(fields)
    const reply=await send<QuoteResponse>(c,{action:'quote',fields,...(rateId?{rate_id:rateId}:{})})
    if(reply.rate_preference==='standard')setPreference('standard')
    if(!reply.offer){setOffer(undefined);setPhase('start');setQuoteFailure(reply);return}
    if(rateId||reply.rate_preference==='standard')setApprovedStandardOffer(reply.offer.id)
    setQuoteMeta(reply);setOffer(reply.offer);setPhase('offered')
 }
 async function submit(){
  if(phase==='start'){await calculate()
  }else if(chat&&offer&&phase==='offered'){
    if(!allowsAccept(preference,offer,approvedStandardOffer))return
    if(expired){setPhase('start');throw Error(uiText("Срок предложения истёк. Получите новый расчёт."))}
    try{await send(chat,{action:'accept',offer_id:offer.id,fields:{contact:contact.trim()}})}
    catch(e){if(e instanceof ApiError&&e.code==='offer_expired_or_replaced'){setOffer(undefined);setPhase('start')}throw e}
    guestSession.forget()  // a submitted request is not a draft: nothing to restore after a reload
    setPhase('submitted')
  }else if(chat&&phase==='submitted'){
    await send(chat,{action:'handoff'});setPhase('waiting');setMode('waiting')
  }
 }
 /** A restored draft comes back with its quoted facts, so a confirmation, a recount or a change uses the same stay. */
 function restoreDraft(back:{chat:Guest,offer:Offer|null,fields:Record<string,unknown>}){
  const f=formOf(back.fields)
  if(f.start)from(f.start);if(f.end)to(f.end);if(f.count)setCount(f.count);if(f.category)setCategory(f.category)
  if(f.children)setChildren(f.children);if(f.kind)setKind(f.kind);if(f.service)setService(f.service);if(f.session)setSession(f.session)
  setQuoted(back.fields);setChat(back.chat)
  const next=phaseOf((back.chat as Guest&{stage:string}).stage,'auto',!!back.offer)
  if(next==='offered'&&back.offer)setOffer(back.offer)
  setPhase(next);setInfo(uiText("Черновик восстановлен: можно продолжить с того же шага."))
 }
 /** AXON 0.77: the guest ends the web session; the old token is refused and the next quote opens a new chat. */
 async function endSession(){
  if(!chat)return
  if((phase==='submitted'||phase==='waiting')&&!confirm(uiText("Заявка не отменится, но изменить или отменить её с этой страницы будет уже нельзя. Завершить сессию?")))return
  const ended=await guestSession.end(chat)
  setChat(undefined);setOffer(undefined);setPhase('start');setMode('auto');setQuoteFailure(null);setQuoteMeta(null);setAskDraft('');setPreference('any');setApprovedStandardOffer(undefined)
  setInfo(ended?uiText("Сессия завершена. Следующий расчёт откроет новый чат."):uiText("Доступ к прежнему чату уже истёк. Следующий расчёт откроет новый чат."))
 }
 /** After a takeover the server refuses guest quote and accept (automation_stopped); the page shows that refusal. */
 async function checkMode(){if(chat)setMode((await api<{mode:string}>(root+'/chats/'+chat.id,undefined,chat.token)).mode)}
 async function requote(){
  if(!chat)return
  try{await send(chat,{action:'quote',fields:quoted})}
  catch(e){await checkMode().catch(()=>undefined);throw e}
  throw Error(uiText("Сервер принял расчёт: диалог снова ведёт ассистент."))
 }
 return <><h1>{uiText("Путь гостя")}</h1><p>{uiText("Оформите учебное обращение и позовите сотрудника. Черновик до подачи можно вернуть после перезагрузки страницы.")}</p>
 {info&&<p role="status">{info}</p>}
 <div className="split"><aside>{[uiText("Расчёт"),uiText("Подтверждение"),uiText("Передача"),uiText("Очередь")].map((x,i)=><div key={x} className={['start','offered','submitted','waiting'][i]===phase?'selected':''}>{i+1}. {x}</div>)}</aside>
 <div className="stack-tight"><form className="panel" onSubmit={ev=>{ev.preventDefault();run(submit)}}>
 <h2>{hotel?(category==='Twin'?uiText("Номер Twin"):locale==='en'?'Room '+category:locale==='ky'?category+' бөлмөсү':'Номер '+category):uiText("Йога")} {chat?'· v'+chat.version:''}</h2>
 {phase==='start'&&<>
 {hotel?<><div className="row"><label>{uiText("Заезд")}<input type="date" required value={start} onChange={e=>{from(e.target.value);changed()}}/></label><label>{uiText("Выезд")}<input type="date" required value={end} onChange={e=>{to(e.target.value);changed()}}/></label></div>
 <div className="row"><label>{uiText("Категория")}<select value={category} onChange={e=>{setCategory(e.target.value);changed()}}>{(choices.category??['Twin']).map(v=><option key={v} value={v}>{v}</option>)}</select></label>
 <label>{uiText("Возраст детей")}<input value={children} maxLength={23} onChange={e=>{setChildren(e.target.value);changed()}} placeholder={uiText("none или возрасты через запятую")}/></label></div>
 <small>{uiText("Учебный каталог продаёт один номер Twin на двух взрослых без детей; для других сочетаний расчёт честно скажет, что предложения нет.")}</small></>
 :<div className="row"><label>{uiText("Услуга")}<select value={service} onChange={e=>setService(e.target.value)}>{(choices.service??['yoga']).map(v=><option key={v} value={v}>{v}</option>)}</select></label>
 <label>{uiText("Вид услуги")}<select value={kind} onChange={e=>setKind(e.target.value)}>{(choices.kind??['class','membership']).map(v=><option key={v} value={v}>{v==='class'?uiText("Занятие"):v==='membership'?uiText("Абонемент"):v}</option>)}</select></label>
 {kind==='class'&&<label>{uiText("Код занятия")}<input value={session} maxLength={64} onChange={e=>setSession(e.target.value)}/></label>}</div>}
 <label>{hotel?uiText("Взрослых · один номер"):uiText("Участников")}<input type="number" min={1} max={hotel?12:8} required value={count||''} onChange={e=>{setCount(+e.target.value);changed()}}/></label>
 {!chat&&<label className="inline"><input type="checkbox" checked={guestSession.remember} onChange={e=>guestSession.setRemember(e.target.checked)}/>{uiText("Запомнить черновик в этом браузере (до суток и до выхода из учётной записи)")}</label>}
 <button className="primary" disabled={!allowsQuote(preference)}>{uiText("Получить расчёт")}</button>{!allowsQuote(preference)&&<p role="status">{rt('guardedCalculate')}</p>}{guidanceIssue&&<QuoteGuidance key={JSON.stringify(guidanceIssue)} reply={guidanceIssue} facts={facts} demo={demo} org={org} preference={preference} onPreference={setPreference} onAsk={ask} onChoose={choose} onRate={id=>run(()=>calculate(id))}/>}</>}
 {phase!=='start'&&offer&&<><div className="quote">{Number(offer.total).toLocaleString(uiFormatLocale())} {offer.currency}</div>
 {phase==='offered'?<><p>{expired?<b className="bad">{uiText("Срок предложения истёк — получите новый расчёт.")}</b>:uiText("Предложение действует до ")+new Date(offer.expires_at).toLocaleTimeString(uiFormatLocale())+'.'}{uiText(" Подтверждение регистрирует обращение без оплаты и брони.")}</p>
 {(preference==='standard'||(quoteMeta&&demo&&verifiedPolicy(quoteMeta,demo)==='optional'))&&<QuoteGuidance key={JSON.stringify(offerGuidance)} reply={offerGuidance} facts={facts} demo={demo} org={org} preference={preference} onPreference={setPreference} onAsk={ask} onChoose={choose} onRate={id=>run(()=>calculate(id))}/>}
 <label>{uiText("Вымышленный контакт")}<input required value={contact} onChange={e=>setContact(e.target.value)}/></label>
 {!allowsAccept(preference,offer,approvedStandardOffer)&&<p role="status">{rt('guardedAccept')}</p>}
 <div className="row"><button className="primary" disabled={expired||!allowsAccept(preference,offer,approvedStandardOffer)}>{uiText("Подтвердить заявку")}</button><button type="button" onClick={()=>setPhase('start')}>{uiText("Пересчитать")}</button></div></>:phase==='submitted'?<><b>{uiText("Подача подтверждена")}</b><button className="primary">{uiText("Позвать сотрудника")}</button></>:<><b>{uiText("Диалог передан в очередь")}</b>
 <p>{uiText("Выйдите и войдите как сотрудник либо примите заявку от лица администратора.")}</p>
 <p role="note">{mode==='human'?uiText("Диалог ведёт сотрудник. Новый расчёт и подтверждение от гостя сервер не принимает."):mode==='waiting'?uiText("Диалог ждёт сотрудника. Расчёт и подтверждение от гостя уже закрыты."):uiText("Диалог снова ведёт ассистент.")}</p>
 <div className="row"><button type="button" onClick={()=>run(checkMode)}>{uiText("Проверить состояние диалога")}</button>
 <button type="button" onClick={()=>run(requote)}>{uiText("Запросить новый расчёт")}</button></div>
 <button type="button" className="primary" onClick={()=>go('cases')}>{uiText("Открыть очередь")}</button></>}</>}
 </form>
 {/* Outside the form: Enter in a date field must not submit «Позвать сотрудника». The core accepts cancel and withdraw
     in any mode, a change only while the assistant leads the dialogue. */}
 {askDraft&&<section className="panel quote-chat-draft"><label>{rt('ask')}<textarea rows={4} maxLength={800} value={askDraft} onChange={e=>setAskDraft(e.target.value)}/></label><small>{rt('draftHint')}</small><a className="quote-chat-link" href={'/part1/chat.html?org='+encodeURIComponent(org)+'&profile=hotel#draft='+encodeURIComponent(askDraft.slice(0,800))} target="_blank" rel="noopener">{rt('ask')}</a></section>}
 {chat&&<div className="row"><button type="button" onClick={()=>run(endSession)}>{uiText("Завершить и начать новый чат")}</button></div>}
 {chat&&offer&&(phase==='submitted'||phase==='waiting')&&<GuestAftercare chat={chat} offer={offer} contact={contact}
  checkIn={hotel?start:null} checkOut={hotel?end:null} canChange={mode==='auto'} run={run}/>}</div></div></>
}

