import {useState,useEffect} from 'react'
import {api,ApiError,root} from './api'
import type {Guest,Offer,Profile} from './api'
import type {Props,Tab} from './shared'
import {GuestAftercare} from './GuestAftercare'
import {useGuestSession} from './useGuestSession'
import {formOf, phaseOf} from './guestSession'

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
 async function submit(){
  if(phase==='start'){
    if(hotel&&start>=end)throw Error('Дата выезда должна быть позже даты заезда.')
    const c=chat||await guestSession.open()
    setChat(c)
    const fields=hotel?{category,adults:count,rooms:1,children_ages:children.trim()||'none',check_in:start,check_out:end}:
      {kind,participants:count,service,...(kind==='class'?{session_id:session.trim()}:{})}
    setQuoted(fields)
    const reply=await send<{offer?:Offer,reason?:string}>(c,{action:'quote',fields})
    if(reply.reason==='package_dates')throw Error('На эти даты действует пакет. Выберите другие даты заезда и выезда.')
    if(reply.reason==='sales_closed')throw Error('Продажи пакета закрыты. Измените даты.')
    if(!reply.offer)throw Error('Предложение не найдено. Проверьте даты и число гостей. Для Twin выберите 2 взрослых.')
    setOffer(reply.offer);setPhase('offered')
  }else if(chat&&offer&&phase==='offered'){
    if(expired){setPhase('start');throw Error('Срок предложения истёк. Получите новый расчёт.')}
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
  setPhase(next);setInfo('Черновик восстановлен: можно продолжить с того же шага.')
 }
 /** AXON 0.77: the guest ends the web session; the old token is refused and the next quote opens a new chat. */
 async function endSession(){
  if(!chat)return
  if((phase==='submitted'||phase==='waiting')&&!confirm('Заявка не отменится, но изменить или отменить её с этой страницы будет уже нельзя. Завершить сессию?'))return
  const ended=await guestSession.end(chat)
  setChat(undefined);setOffer(undefined);setPhase('start');setMode('auto')
  setInfo(ended?'Сессия завершена. Следующий расчёт откроет новый чат.':'Доступ к прежнему чату уже истёк. Следующий расчёт откроет новый чат.')
 }
 /** After a takeover the server refuses guest quote and accept (automation_stopped); the page shows that refusal. */
 async function checkMode(){if(chat)setMode((await api<{mode:string}>(root+'/chats/'+chat.id,undefined,chat.token)).mode)}
 async function requote(){
  if(!chat)return
  try{await send(chat,{action:'quote',fields:quoted})}
  catch(e){await checkMode().catch(()=>undefined);throw e}
  throw Error('Сервер принял расчёт: диалог снова ведёт ассистент.')
 }
 return <><h1>Путь гостя</h1><p>Оформите учебное обращение и позовите сотрудника. Черновик до подачи можно вернуть после перезагрузки страницы.</p>
 {info&&<p role="status">{info}</p>}
 <div className="split"><aside>{['Расчёт','Подтверждение','Передача','Очередь'].map((x,i)=><div key={x} className={['start','offered','submitted','waiting'][i]===phase?'selected':''}>{i+1}. {x}</div>)}</aside>
 <div className="stack-tight"><form className="panel" onSubmit={ev=>{ev.preventDefault();run(submit)}}>
 <h2>{hotel?'Номер Twin':'Йога'} {chat?'· v'+chat.version:''}</h2>
 {phase==='start'&&<>
 {hotel?<><div className="row"><label>Заезд<input type="date" required value={start} onChange={e=>from(e.target.value)}/></label><label>Выезд<input type="date" required value={end} onChange={e=>to(e.target.value)}/></label></div>
 <div className="row"><label>Категория<select value={category} onChange={e=>setCategory(e.target.value)}>{(choices.category??['Twin']).map(v=><option key={v} value={v}>{v}</option>)}</select></label>
 <label>Возраст детей<input value={children} maxLength={23} onChange={e=>setChildren(e.target.value)} placeholder="none или возрасты через запятую"/></label></div>
 <small>Учебный каталог продаёт один номер Twin на двух взрослых без детей; для других сочетаний расчёт честно скажет, что предложения нет.</small></>
 :<div className="row"><label>Услуга<select value={service} onChange={e=>setService(e.target.value)}>{(choices.service??['yoga']).map(v=><option key={v} value={v}>{v}</option>)}</select></label>
 <label>Вид услуги<select value={kind} onChange={e=>setKind(e.target.value)}>{(choices.kind??['class','membership']).map(v=><option key={v} value={v}>{v==='class'?'Занятие':v==='membership'?'Абонемент':v}</option>)}</select></label>
 {kind==='class'&&<label>Код занятия<input value={session} maxLength={64} onChange={e=>setSession(e.target.value)}/></label>}</div>}
 <label>{hotel?'Взрослых · один номер':'Участников'}<input type="number" min={1} max={hotel?12:8} required value={count||''} onChange={e=>setCount(+e.target.value)}/></label>
 {!chat&&<label className="inline"><input type="checkbox" checked={guestSession.remember} onChange={e=>guestSession.setRemember(e.target.checked)}/>Запомнить черновик в этом браузере (до суток и до выхода из учётной записи)</label>}
 <button className="primary">Получить расчёт</button></>}
 {phase!=='start'&&offer&&<><div className="quote">{Number(offer.total).toLocaleString('ru-RU')} {offer.currency}</div>
 {phase==='offered'?<><p>{expired?<b className="bad">Срок предложения истёк — получите новый расчёт.</b>:'Предложение действует до '+new Date(offer.expires_at).toLocaleTimeString('ru-RU')+'.'} Подтверждение регистрирует обращение без оплаты и брони.</p>
 <label>Вымышленный контакт<input required value={contact} onChange={e=>setContact(e.target.value)}/></label>
 <div className="row"><button className="primary" disabled={expired}>Подтвердить заявку</button><button type="button" onClick={()=>setPhase('start')}>Пересчитать</button></div></>:phase==='submitted'?<><b>Подача подтверждена</b><button className="primary">Позвать сотрудника</button></>:<><b>Диалог передан в очередь</b>
 <p>Выйдите и войдите как сотрудник либо примите заявку от лица администратора.</p>
 <p role="note">{mode==='human'?'Диалог ведёт сотрудник. Новый расчёт и подтверждение от гостя сервер не принимает.':mode==='waiting'?'Диалог ждёт сотрудника. Расчёт и подтверждение от гостя уже закрыты.':'Диалог снова ведёт ассистент.'}</p>
 <div className="row"><button type="button" onClick={()=>run(checkMode)}>Проверить состояние диалога</button>
 <button type="button" onClick={()=>run(requote)}>Запросить новый расчёт</button></div>
 <button type="button" className="primary" onClick={()=>go('cases')}>Открыть очередь</button></>}</>}
 </form>
 {/* Outside the form: Enter in a date field must not submit «Позвать сотрудника». The core accepts cancel and withdraw
     in any mode, a change only while the assistant leads the dialogue. */}
 {chat&&<div className="row"><button type="button" onClick={()=>run(endSession)}>Завершить и начать новый чат</button></div>}
 {chat&&offer&&(phase==='submitted'||phase==='waiting')&&<GuestAftercare chat={chat} offer={offer} contact={contact}
  checkIn={hotel?start:null} checkOut={hotel?end:null} canChange={mode==='auto'} run={run}/>}</div></div></>
}

