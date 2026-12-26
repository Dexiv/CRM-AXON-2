import {useEffect,useRef,useState} from 'react'
import {api,root} from '../api'
import {formatLocale,useLocale} from '../i18n/locale'
import {hotelToday,shiftDate,dateLabel} from './rules'
import {categoryLabels,periodNights,safeRoomNights,validPeriod} from './roomNightRules'
import type {RoomNights,RoomCounts,Period} from './roomNightRules'
import './roomNightAnalytics.css'

const copy={
 title:['Номероночи: планирование','Бөлмө-түндөр: пландоо','Room-nights: planning'],
 intro:['Текущий план распределения номеров по датам; отдельно от заявок и сумм CRM.','Бөлмөлөрдүн күндөр боюнча учурдагы планы; CRM өтүнмөлөрүнөн жана суммаларынан өзүнчө.','Current room allocation by date, separate from CRM requests and amounts.'],
 start:['Начало периода','Мөөнөттүн башталышы','Period start'],
 end:['Выезд (не входит в период)','Чыгуу күнү (мөөнөткө кирбейт)','Checkout (excluded)'],
 seven:['7 ночей','7 түн','7 nights'],
 thirty:['30 ночей','30 түн','30 nights'],
 refresh:['Показать период','Мөөнөттү көрсөтүү','Show period'],
 validating:['Проверяем календарь…','Календарь текшерилүүдө…','Checking calendar…'],
 invalid:['Выберите от 1 до 30 ночей.','1ден 30га чейин түн тандаңыз.','Choose 1 to 30 nights.'],
 source:['Учебный реестр','Окуу реестри','Demo ledger'],
 missing:['Нет проверенного источника или периода в его пределах. Показатели неизвестны, а не равны нулю.','Текшерилген булак же анын чегиндеги мөөнөт жок. Көрсөткүчтөр нөл эмес, белгисиз.','No verified source or covered period. Metrics are unknown, not zero.'],
 failed:['Не удалось проверить данные. Повторите запрос.','Маалыматтарды текшерүү мүмкүн болгон жок. Кайра сураңыз.','Could not verify the data. Try again.'],
 changed:['Нажмите «Показать период», чтобы проверить новые даты.','Жаңы күндөрдү текшерүү үчүн «Мөөнөттү көрсөтүү» баскычын басыңыз.','Select Show period to check the new dates.'],
 supply:['Номероночи в эксплуатации','Иштеген бөлмө-түндөр','In-service room-nights'],
 free:['Свободные номероночи','Бош бөлмө-түндөр','Free room-nights'],
 held:['Временный резерв','Убактылуу резерв','Temporary holds'],
 confirmed:['Локально подтверждено','Жергиликтүү тастыкталган','Locally confirmed'],
 out:['Вне эксплуатации','Иштебеген','Out of service'],
 gross:['Всего до исключения','Чыгарып салууга чейинки жалпысы','Total before exclusions'],
 confirmedShare:['Доля подтверждённых','Тастыкталгандардын үлүшү','Confirmed share'],
 blockedShare:['Доля занятых планом (с резервами)','Планда бөлүнгөн үлүш (резервдер менен)','Allocated share (incl. holds)'],
 date:['Ночь','Түн','Night'],
 category:['Категория','Категория','Room type'],
 byDate:['Распределение по ночам','Түндөр боюнча бөлүштүрүү','Allocation by night'],
 byCategory:['По категориям','Категориялар боюнча','By room type'],
 info:['Не фактическая загрузка: локальные подтверждения и временные удержания не доказывают заселение или оплату. Фактическая загрузка и выручка неизвестны.','Бул иш жүзүндөгү толуу эмес: жергиликтүү тастыктоолор жана убактылуу резервдер коноктун жайгашуусун же төлөмдү далилдебейт. Иш жүзүндөгү толуу жана киреше белгисиз.','Not actual occupancy: local confirmations and holds do not prove check-in or payment. Actual occupancy and revenue are unknown.'],
 formula:['Доли рассчитаны от номероночей в эксплуатации. Выведенные из работы номера, отменённые и истёкшие резервы не занимают номероночи. Свободные ночи не гарантируют один свободный номер на весь срок.','Үлүштөр иштеген бөлмө-түндөрдөн эсептелди. Иштебеген бөлмөлөр, жокко чыгарылган жана мөөнөтү өткөн резервдер бөлмө-түндөрдү ээлебейт. Бош түндөр бүт мөөнөткө бир бөлмөнүн бош болушуна кепилдик бербейт.','Shares use in-service room-nights. Out-of-service rooms are excluded; cancelled and expired holds do not consume supply. Free nights do not guarantee a single room for the whole stay.'],
 checked:['Проверено','Текшерилди','Checked'],
 unavailable:['Неизвестно','Белгисиз','Unknown'],
} as const

const fresh=(n=7):Period=>{const arrival=hotelToday();return {arrival,departure:shiftDate(arrival,n)}}

export function RoomNightAnalytics(){
 const locale=useLocale(), idx=locale==='ru'?0:locale==='ky'?1:2
 const tr=(key:keyof typeof copy)=>copy[key][idx]
 const [period,setPeriod]=useState<Period>(fresh)
 const [data,setData]=useState<RoomNights|null>(null)
 const [state,setState]=useState<'idle'|'loading'|'ready'|'error'|'invalid'>('idle')
 const generation=useRef(0),active=useRef(true),scope=root
 async function read(next:Period){
   const request=++generation.current
   setData(null)
   if(!validPeriod(next)){setState('invalid');return}
   setState('loading')
   try {
     const value=await api<unknown>(scope+'/part1/room-nights?'+new URLSearchParams(next))
     if(!safeRoomNights(value,next))throw Error('invalid room-night evidence')
     if(active.current&&generation.current===request){setData(value);setState('ready')}
   }catch{if(active.current&&generation.current===request)setState('error')}
 }
 useEffect(()=>{active.current=true;void read(period);return()=>{active.current=false;generation.current++}},[scope])
 function edit(next:Period){generation.current++;setPeriod(next);setData(null);setState('idle')}
 function preset(n:number){const next=fresh(n);edit(next);void read(next)}
 const num=(n:number)=>n.toLocaleString(formatLocale(locale))
 const percent=(v:number|null)=>v===null?'—':v.toLocaleString(formatLocale(locale),{style:'percent',maximumFractionDigits:1})
 const c=data?.counts
 const timestamp=data?.checked_at&&Number.isFinite(Date.parse(data.checked_at))?new Date(data.checked_at).toLocaleString(formatLocale(locale),{timeZone:'Asia/Bishkek',dateStyle:'short',timeStyle:'short'}):null
 const bar=(counts:RoomCounts)=>counts.supply>0?<span className="rn-segments" aria-hidden="true">
   <span className="rn-free" style={{flex:counts.free}}/><span className="rn-held" style={{flex:counts.held}}/><span className="rn-confirmed" style={{flex:counts.confirmed}}/>
 </span>:null
 const cell=(k:'supply'|'free'|'held'|'confirmed'|'out_of_service',v:RoomCounts)=><td>{num(v[k])}</td>
 const table=(rows:{key:string;label:string;counts:RoomCounts}[],first:'date'|'category',caption:'byDate'|'byCategory')=><div className="rn-scroll" tabIndex={0} aria-label={tr(caption)}><table className="rn-table"><caption>{tr(caption)}</caption><thead><tr><th scope="col">{tr(first)}</th><th scope="col">{tr('supply')}</th><th scope="col">{tr('free')}</th><th scope="col">{tr('held')}</th><th scope="col">{tr('confirmed')}</th><th scope="col">{tr('out')}</th></tr></thead>
 <tbody>{rows.map(row=><tr key={row.key}><th scope="row">{row.label}{bar(row.counts)}</th>{cell('supply',row.counts)}{cell('free',row.counts)}{cell('held',row.counts)}{cell('confirmed',row.counts)}{cell('out_of_service',row.counts)}</tr>)}</tbody></table></div>
 return <section className="rn-panel panel" aria-labelledby="rn-title"><header><div><h2 id="rn-title">{tr('title')}</h2><p>{tr('intro')}</p></div>{data?.status==='known'&&<span className="rn-badge">{tr('source')}</span>}</header>
   <form noValidate className="rn-form" onSubmit={e=>{e.preventDefault();void read(period)}}>
     <label>{tr('start')}<input type="date" value={period.arrival} onChange={e=>edit({...period,arrival:e.target.value})}/></label><label>{tr('end')}<input type="date" min={shiftDate(period.arrival,1)} max={shiftDate(period.arrival,30)} value={period.departure} onChange={e=>edit({...period,departure:e.target.value})}/></label>
     <div className="rn-controls"><button type="button" onClick={()=>preset(7)}>{tr('seven')}</button><button type="button" onClick={()=>preset(30)}>{tr('thirty')}</button><button type="submit" disabled={state==='loading'}>{tr('refresh')}</button></div>
   </form>
   <div role="status" aria-live="polite" className="rn-status">{state==='loading'?tr('validating'):state==='invalid'?tr('invalid'):state==='error'?tr('failed'):state==='idle'?tr('changed'):data?.status==='unknown'?tr('missing'):timestamp?tr('checked')+': '+timestamp+' (Asia/Bishkek)':''}</div>
   {data?.status==='known'&&c&&<><p className="rn-span">{dateLabel(data.arrival,locale)} – {dateLabel(shiftDate(data.departure,-1),locale)} · {num(periodNights(period))} {locale==='ru'?'ноч.':locale==='ky'?'түн':'nights'}</p>
     <div className="rn-stats">{(['supply','free','held','confirmed'] as const).map(k=><div key={k} className={'rn-stat rn-stat-'+k}><small>{tr(k)}</small><strong data-room-count={k}>{num(c[k])}</strong></div>)}</div>
     <div className="rn-shares"><div>{bar(c)}<small>{tr('gross')}: {num(c.gross)} · {tr('out')}: {num(c.out_of_service)}</small></div><div><small>{tr('confirmedShare')}</small><strong>{percent(data.confirmed_ratio)}</strong></div><div><small>{tr('blockedShare')}</small><strong>{percent(data.blocked_ratio)}</strong></div></div>
     <p className="rn-note">{tr('formula')}</p>
     {table(data.days.map(d=>({key:d.date,label:dateLabel(d.date,locale),counts:d.counts})),'date','byDate')}
     <details><summary>{tr('byCategory')}</summary>{table(data.categories.map(r=>({key:r.code,label:categoryLabels[r.code],counts:r.counts})),'category','byCategory')}</details>
   </>}
   <p className="rn-disclaimer">{tr('info')}</p>
 </section>
}
