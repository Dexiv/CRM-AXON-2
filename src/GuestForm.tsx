import {useState} from 'react'
import {api,root} from './api'
import type {Guest,Offer} from './api'
import type {Props,Tab} from './shared'

export function GuestForm({run,code,go,arrival}:Props&{go:(tab:Tab)=>void,arrival:string}){
 const [chat,setChat]=useState<Guest>()
 const [offer,setOffer]=useState<Offer>()
 const [phase,setPhase]=useState<'start'|'offered'|'submitted'|'waiting'>('start')
 const [count,setCount]=useState(2)
 const [start,from]=useState(arrival)
 const [end,to]=useState(new Date(Date.parse(arrival)+172800000).toISOString().slice(0,10))
 const [kind,setKind]=useState('class')
 const [contact,setContact]=useState('guest@example.invalid')
 const hotel=code==='hotel'
 async function send<T>(c:Guest,command:object){
   return api<T>(root+'/chats/'+c.id,{...command,case_id:c.case_id,event_id:crypto.randomUUID()},c.token)
 }
 async function submit(){
  if(phase==='start'){
    if(hotel&&start>=end)throw Error('Дата выезда должна быть позже даты заезда.')
    const c=chat||await api<Guest>(root+'/chats',{profile:code})
    setChat(c)
    const fields=hotel?{category:'Twin',adults:count,rooms:1,children_ages:'none',check_in:start,check_out:end}:
      {kind,participants:count,service:'yoga',...(kind==='class'?{session_id:'slot-1'}:{})}
    const reply=await send<{offer?:Offer,reason?:string}>(c,{action:'quote',fields})
    if(reply.reason==='package_dates')throw Error('На эти даты действует пакет. Выберите другие даты заезда и выезда.')
    if(reply.reason==='sales_closed')throw Error('Продажи пакета закрыты. Измените даты.')
    if(!reply.offer)throw Error('Предложение не найдено. Проверьте даты и число гостей. Для Twin выберите 2 взрослых.')
    setOffer(reply.offer);setPhase('offered')
  }else if(chat&&offer&&phase==='offered'){
    await send(chat,{action:'accept',offer_id:offer.id,fields:{contact:contact.trim()}})
    setPhase('submitted')
  }else if(chat&&phase==='submitted'){
    await send(chat,{action:'handoff'});setPhase('waiting')
  }
 }
 return <><h1>Путь гостя</h1><p>Оформите учебное обращение и позовите сотрудника. После ухода со страницы гостевая сессия завершится.</p>
 <div className="split"><aside>{['Расчёт','Подтверждение','Передача','Очередь'].map((x,i)=><div key={x} className={['start','offered','submitted','waiting'][i]===phase?'selected':''}>{i+1}. {x}</div>)}</aside>
 <form className="panel" onSubmit={ev=>{ev.preventDefault();run(submit)}}>
 <h2>{hotel?'Номер Twin':'Йога'} {chat?'· v'+chat.version:''}</h2>
 {phase==='start'&&<>
 {hotel?<div className="row"><label>Заезд<input type="date" required value={start} onChange={e=>from(e.target.value)}/></label><label>Выезд<input type="date" required value={end} onChange={e=>to(e.target.value)}/></label></div>:<label>Услуга<select value={kind} onChange={e=>setKind(e.target.value)}><option value="class">Занятие</option><option value="membership">Абонемент</option></select></label>}
 <label>{hotel?'Взрослых · 1 номер, без детей':'Участников'}<input type="number" min={1} max={hotel?12:8} required value={count||''} onChange={e=>setCount(+e.target.value)}/></label>
 <button className="primary">Получить расчёт</button></>}
 {phase!=='start'&&offer&&<><div className="quote">{Number(offer.total).toLocaleString('ru-RU')} {offer.currency}</div>
 {phase==='offered'?<><p>Предложение действует до {new Date(offer.expires_at).toLocaleTimeString('ru-RU')}. Подтверждение регистрирует обращение без оплаты и брони.</p>
 <label>Вымышленный контакт<input required value={contact} onChange={e=>setContact(e.target.value)}/></label>
 <div className="row"><button className="primary">Подтвердить заявку</button><button type="button" onClick={()=>setPhase('start')}>Пересчитать</button></div></>:phase==='submitted'?<><b>Подача подтверждена</b><button className="primary">Позвать сотрудника</button></>:<><b>Диалог передан в очередь</b>
 <p>Выйдите и войдите как сотрудник либо примите заявку от лица администратора.</p>
 <button type="button" className="primary" onClick={()=>go('cases')}>Открыть очередь</button></>}</>}
 </form></div></>
}

