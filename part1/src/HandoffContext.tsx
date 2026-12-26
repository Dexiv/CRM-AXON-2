import {useEffect,useState} from 'react'
import {api,root} from './api'
import {formatDateTime,useLocale,getLocale} from './i18n/locale'
import type {Locale} from './i18n/locale'
import type {Facts} from './staffIntakeRules'
import './handoffContext.css'

type Stay={arrival?:string,departure?:string,guests?:number,category?:string}
type Evidence={decision:string,source:string,state:string,checked_at:string|null,data_as_of:string|null,recorded_at:string,
  requested:Stay,adults_only:boolean,need:string,categories:{category:string,capacity:number,available_units:number}[],
  package_policy:string,rate_preference:string|null,missing:string[]}
export type HandoffData={applicable:boolean,case_id:string,chat_id:string,case_number:number,mode:string,
  fields:Facts,request:Stay,draft_fields:Facts,rate_preference:string|null,preference_scope:Stay,
  handoff_reason:string|null,handoff_at:string|null,evidence:Evidence|null,event_ref:string|null,message_seq:number|null}
type Copy=readonly [string,string,string]
const texts:Record<string,Copy>={
 title:['Контекст для сотрудника','Кызматкер үчүн маалымат','Staff handoff context'],
 subtitle:['Запрошенные условия отдельно от снимка наличия. Это не подтверждение брони.','Суралган шарттар бош бөлмөлөрдүн маалыматынын көчүрмөсүнөн өзүнчө. Бул бронь ырастоосу эмес.','Requested conditions are separate from the availability snapshot. This is not a booking confirmation.'],
 given:['Записанные поля заявки','Өтүнмөнүн жазылган талаалары','Recorded request fields'],
 requested:['Последний запрос гостя','Коноктун акыркы өтүнүчү','Latest guest request'],
 noFields:['Нет проверяемых полей. Уточните по переписке.','Текшериле турган талаалар жок. Кат алышуудан тактаңыз.','No validated fields. Check the conversation.'],
 arrival:['Заезд','Келүү','Check-in'],departure:['Выезд','Кетүү','Check-out'],guests:['Гостей','Коноктор','Guests'],category:['Категория','Категория','Category'],
 adults:['Взрослых','Чоң кишилер','Adults'],rooms:['Номеров','Бөлмөлөр','Rooms'],children:['Дети (возраст)','Балдар (жашы)','Children (ages)'],none:['без детей','балдар жок','no children'],
 adultsOnly:['Все гости взрослые (указано явно)','Бардык коноктор чоң кишилер (ачык көрсөтүлгөн)','All guests adults (explicitly stated)'],
 pref:['Предпочтение: без пакета','Каалоо: пакетсиз','Preference: room only'],
 prefScope:['Условия, при которых гость выбрал тариф без пакета','Конок пакетсиз тарифти тандаган шарттар','Conditions for the room-only preference'],
 reason:['Причина передачи','Өткөрүп берүүнүн себеби','Handoff reason'],
 guest_requested:['Гость попросил сотрудника','Конок кызматкерди сурады','Guest requested staff'],
 inventory_review:['Нужно проверить условия проживания','Жашоо шарттарын текшерүү керек','Stay conditions need review'],
 stale_delivery:['Ответ не отправлен: данные изменились или устарели','Жооп жөнөтүлгөн жок: маалымат өзгөргөн же эскирген','Reply withheld: data changed or expired'],
 assistant_unverified:['Ассистент не смог надёжно проверить ответ','Жардамчы жоопту ишенимдүү текшере алган жок','Assistant could not verify an answer'],
 assistant_unavailable:['Ассистент недоступен','Жардамчы жеткиликтүү эмес','Assistant unavailable'],
 assistant_review:['Требуется проверка сотрудником','Кызматкердин текшерүүсү керек','Staff review required'],
 secure_form:['Требуется защищённая форма','Корголгон форма керек','Secure form required'],
 conversation_handoff:['Диалог передан сотруднику','Диалог кызматкерге өткөрүлдү','Conversation handed to staff'],
 sales_request:['Заявка в работе отдела продаж','Өтүнмө сатуу бөлүмүндө','Sales team request'],
 staff_intake:['Обращение записано сотрудником','Өтүнмөнү кызматкер жазды','Recorded by staff'],
 staff_review:['Нужна проверка сотрудника','Кызматкердин текшерүүсү керек','Staff review required'],
 evidence:['Проверка наличия','Бош бөлмөлөрдү текшерүү','Availability check'],
 fresh_snapshot:['Свежий снимок, не гарантия','Жаңы маалымат көчүрмөсү, кепилдик эмес','Fresh snapshot, not a guarantee'],
 stale:['Устарел — перепроверьте','Эскирген — кайра текшериңиз','Expired — recheck'],
 superseded:['После проверки появились новые данные','Текшерүүдөн кийин жаңы маалымат пайда болду','New information after check'],
 unverified:['Не подтверждено источником','Булак ырастаган жок','Not verified by source'],
 available:['Наличие в снимке подтверждено','Көчүрмөдө бош бөлмө бар','Available in snapshot'],
 unavailable:['В снимке нет подходящего номера','Көчүрмөдө ылайыктуу бөлмө жок','No suitable room in snapshot'],
 unknown:['Наличие неизвестно','Бош бөлмө белгисиз','Availability unknown'],
 clarify:['Нужны уточнения','Тактоо керек','Clarification needed'],
 handoff:['Нужен сотрудник','Кызматкер керек','Staff needed'],
 local_demo:['Учебный реестр (не реальный отель)','Окуу реестри (чыныгы мейманкана эмес)','Training inventory (not live hotel)'],
 pms_snapshot:['Выгрузка учётной системы','Эсеп системасынын көчүрмөсү','Hotel-management export'],
 noSource:['Источник отсутствует','Булак жок','No source'],
 checked:['Проверено','Текшерилген','Checked'],
 asOf:['Данные на','Маалымат убактысы','Data as of'],
 recorded:['Событие записано','Окуя катталды','Event recorded'],
 capacity:['Вместимость не подходит','Сыйымдуулугу туура келбейт','Capacity mismatch'],
 no_units:['Нет свободного подходящего номера','Ылайыктуу бош бөлмө жок','No suitable free room'],
 capacityLabel:['Вместимость','Сыйымдуулук','Capacity'],
 stock:['Свободных в снимке','Көчүрмөдөгү бош бөлмөлөр','Free in snapshot'],
 package:['Условия пакета','Пакет шарттары','Package policy'],
 mandatory:['Учебный каталог: обязателен пакет; реальные условия не проверены','Окуу каталогунда пакет милдеттүү; чыныгы шарттар текшерилген жок','Training catalog: package required; live hotel terms unverified'],
 optional:['Учебный каталог: обычный тариф разрешён','Окуу каталогунда кадимки тарифке уруксат бар','Training catalog: regular rate allowed'],
 policyUnknown:['Реальные условия пакета не подтверждены','Чыныгы пакет шарттары ырасталган жок','Real hotel package policy not verified'],
 copy:['Копировать сводку','Кыскача маалыматты көчүрүү','Copy summary'],
 copied:['Сводка скопирована. Ничего не отправлено.','Маалымат көчүрүлдү. Эч нерсе жөнөтүлгөн жок.','Summary copied. Nothing sent.'],
 manualCopy:['Выделите и скопируйте текст.','Текстти тандап, көчүрүңүз.','Select and copy the text.'],
 use:['Использовать условия в черновике','Шарттарды долбоордо колдонуу','Use conditions in draft'],
 useHint:['Подставляются только поля запроса гостя, не цена и не остаток. Проверьте и исправьте перед сохранением.','Коноктун өтүнмө талаалары гана коюлат, баа жана бош бөлмө эмес. Сактоодон мурун текшерип оңдоңуз.','Only requested fields are inserted, not price or stock. Review and correct before saving.'],
 history:['К переписке и истории','Кат алышуу жана тарых','Conversation and history'],
 event:['Событие проверки','Текшерүү окуясы','Check event'],
 error:['Контекст не удалось загрузить.','Маалыматты жүктөө мүмкүн болгон жок.','Could not load handoff context.'],
 web_owner_required:['Сначала возьмите переданный веб-диалог на себя.','Адегенде өткөрүлгөн веб-диалогду өзүңүзгө алыңыз.','First take ownership of the transferred web dialogue.'],
 web_handoff_required:['Сначала передайте диалог сотруднику.','Адегенде диалогду кызматкерге өткөрүңүз.','First hand the dialogue to staff.'],
 web_handoff_context_required:['Нет записанных условий для оформления из веб-диалога.','Веб-диалогдон катталган шарттар жок.','No recorded conditions for a request from the web dialogue.'],
 guest_request_exists:['Гость уже подал заявку: используйте существующую карточку.','Конок өтүнмө жөнөткөн: бар карточканы колдонуңуз.','Guest already submitted a request: use the existing card.'],
 webSource:['Веб-чат','Веб-чат','Web chat'],
 webForm:['Проверьте запрос гостя и данные перед записью. Это запись сотрудника из веб-чата, а не согласие гостя. Escape — закрыть форму.',
  'Жазуудан мурун коноктун өтүнмөсүн жана маалыматты текшериңиз. Бул веб-чаттан кызматкердин жазуусу, коноктун макулдугу эмес. Escape — жабуу.',
  'Review the guest request and its data before recording it. This is a staff record from the web chat, not guest consent. Escape — close.']
}
const index:Record<Locale,0|1|2>={ru:0,ky:1,en:2}
function label(k:string,locale:Locale):string{return texts[k]?.[index[locale]]??texts.staff_review[index[locale]]}
export const handoffLabel=(key:string)=>label(key,getLocale())
export const handoffReason=(key:string)=>Object.hasOwn(texts,key)?handoffLabel(key):null
const cat:Record<string,string>={standard_twin:'Standard Twin',standard_double:'Standard Double',comfort:'Comfort',family:'Family'}
const fieldNames:Record<string,string>={check_in:'arrival',check_out:'departure',guest_count:'guests',rooms:'rooms',adults:'adults',children_ages:'children',category:'category'}
function stayLines(stay:Stay,t:(k:string)=>string):[string,string][]{
  const entries:[string,string][]=[]
  if(stay.arrival)entries.push([t('arrival'),stay.arrival])
  if(stay.departure)entries.push([t('departure'),stay.departure])
  if(stay.guests)entries.push([t('guests'),String(stay.guests)])
  if(stay.category)entries.push([t('category'),cat[stay.category]??stay.category])
  return entries
}
function fieldLines(fields:Facts,t:(k:string)=>string):[string,string][]{
  return Object.entries(fields).filter(([k])=>Object.hasOwn(fieldNames,k)).map(([k,v])=>[t(fieldNames[k]),k==='children_ages'&&v==='none'?t('none'):String(v)])
}
export function useHandoffContext(caseId:string,stamp:string){
  const [value,setValue]=useState<HandoffData|null>(null),[error,setError]=useState(false)
  useEffect(()=>{
    let active=true
    const path=root+'/part1/cases/'+caseId+'/handoff-context'
    api<HandoffData>(path).then(v=>{if(active){setValue(v.applicable&&v.case_id===caseId?v:null);setError(false)}})
      .catch(e=>{if(active&&!(e instanceof Error&&e.name==='AbortError')){setValue(null);setError(true)}})
    return()=>{active=false}
  },[caseId,stamp])
  return {data:value?.case_id===caseId?value:null,error}
}
function freshness(e:Evidence,now:number){
  if(e.state!=='fresh_snapshot')return e.state
  const a=Date.parse(e.checked_at??''),b=Date.parse(e.data_as_of??'')
  return Number.isFinite(a)&&Number.isFinite(b)&&now-a<=300000&&now-b<=300000?'fresh_snapshot':'stale'
}
function lines(data:HandoffData,locale:Locale,now:number){
  const t=(k:string)=>label(k,locale),e=data.evidence,out=[t('title')+' · #'+data.case_number,t('subtitle')]
  const f=fieldLines(data.fields,t),r=stayLines(data.request,t)
  if(f.length)out.push(t('given')+':',...f.map(([k,v])=>k+': '+v))
  if(r.length)out.push(t('requested')+':',...r.map(([k,v])=>k+': '+v))
  if(e?.adults_only)out.push(t('adultsOnly'))
  if(data.rate_preference==='standard')out.push(t('pref'),...stayLines(data.preference_scope,t).map(([k,v])=>k+': '+v))
  if(data.handoff_reason)out.push(t('reason')+': '+t(data.handoff_reason))
  if(e){
    out.push(t('evidence')+': '+t(freshness(e,now))+' · '+t(e.decision),t(e.source==='none'?'noSource':e.source))
    if(e.checked_at)out.push(t('checked')+': '+formatDateTime(e.checked_at,{dateStyle:'short',timeStyle:'short'},locale))
    if(e.data_as_of)out.push(t('asOf')+': '+formatDateTime(e.data_as_of,{dateStyle:'short',timeStyle:'short'},locale))
    if(e.need!=='none')out.push(t(e.need))
    for(const row of e.categories)out.push((cat[row.category]??row.category)+' · '+t('capacityLabel')+': '+row.capacity+' · '+t('stock')+': '+row.available_units)
    out.push(t('package')+': '+t(e.package_policy==='unknown'?'policyUnknown':e.package_policy))
  }
  return out.join('\n')
}
export function HandoffContext({data,error,onUse,onHistory}:{data:HandoffData|null,error?:boolean,onUse?:(facts:Facts)=>void,onHistory?:()=>void}){
  const locale=useLocale(),t=(k:string)=>label(k,locale)
  const [now,setNow]=useState(Date.now()),[copy,setCopy]=useState<'idle'|'copied'|'manual'>('idle')
  useEffect(()=>{const timer=window.setInterval(()=>setNow(Date.now()),30000);return()=>window.clearInterval(timer)},[])
  useEffect(()=>{setCopy('idle')},[data?.case_id,data?.event_ref])
  if(error)return <small className="handoff-neutral" role="status">{t('error')}</small>
  if(!data)return null
  const e=data.evidence,f=fieldLines(data.fields,t),r=stayLines(data.request,t),p=stayLines(data.preference_scope,t)
  const draw=(pairs:[string,string][])=>pairs.length?<dl className="handoff-facts">{pairs.map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>:<small>{t('noFields')}</small>
  async function copySummary(){try{if(!navigator.clipboard)throw Error('clipboard');await navigator.clipboard.writeText(lines(data!,locale,Date.now()));setCopy('copied')}catch{setCopy('manual')}}
  return <section className="handoff-context" aria-label={t('title')}>
    <div className="handoff-heading"><h3>{t('title')}</h3><span>№{data.case_number}</span></div>
    <p>{t('subtitle')}</p>
    {f.length>0&&<div className="handoff-block"><h4>{t('given')}</h4>{draw(f)}</div>}
    <div className="handoff-block"><h4>{t('requested')}</h4>{draw(r)}
      {e?.adults_only&&<small>{t('adultsOnly')}</small>}</div>
    {data.rate_preference==='standard'&&<div className="handoff-pref"><b>{t('pref')}</b>
      {p.length>0&&<><small>{t('prefScope')}</small>{draw(p)}</>}</div>}
    {data.handoff_reason&&<div className="handoff-block"><h4>{t('reason')}</h4><p>{t(data.handoff_reason)}</p>
      {data.handoff_at&&<small>{formatDateTime(data.handoff_at,{dateStyle:'short',timeStyle:'short'},locale)}</small>}</div>}
    {e&&<div className="handoff-block">
      <h4>{t('evidence')}</h4>
      <span className={'handoff-badge '+(freshness(e,now)==='fresh_snapshot'?'fresh':'uncertain')}>{t(freshness(e,now))}</span>
      <p>{t(e.decision)} · {t(e.source==='none'?'noSource':e.source)}</p>
      {e.checked_at&&<small>{t('checked')}: {formatDateTime(e.checked_at,{dateStyle:'short',timeStyle:'short'},locale)}</small>}
      {e.data_as_of&&e.data_as_of!==e.checked_at&&<small>{t('asOf')}: {formatDateTime(e.data_as_of,{dateStyle:'short',timeStyle:'short'},locale)}</small>}
      {e.need!=='none'&&<p className="handoff-warning">{t(e.need)}</p>}
      {e.categories.length>0&&<div className="handoff-categories">{e.categories.map(row=><div key={row.category}><b>{cat[row.category]??row.category}</b><small>{t('capacityLabel')}: {row.capacity} · {t('stock')}: {row.available_units}</small></div>)}</div>}
      <small>{t('package')}: {t(e.package_policy==='unknown'?'policyUnknown':e.package_policy)}</small>
      {data.event_ref&&<details className="handoff-event"><summary>{t('event')}</summary>
        <code>{data.event_ref}</code><small>{t('recorded')}: {formatDateTime(e.recorded_at,{dateStyle:'short',timeStyle:'short'},locale)}</small></details>}
    </div>}
    <div className="handoff-actions"><button type="button" onClick={()=>void copySummary()}>{t('copy')}</button>
      {onHistory&&<button type="button" onClick={onHistory}>{t('history')}</button>}
      {onUse&&Object.keys(data.draft_fields).length>0&&<button type="button" className="primary" onClick={()=>onUse(data.draft_fields)}>{t('use')}</button>}</div>
    {onUse&&Object.keys(data.draft_fields).length>0&&<small>{t('useHint')}</small>}
    {copy==='copied'&&<small role="status">{t('copied')}</small>}
    {copy==='manual'&&<label>{t('manualCopy')}<textarea readOnly value={lines(data,locale,now)} rows={5} onFocus={e=>e.target.select()}/></label>}
  </section>
}
export function CaseHandoffContext({caseId,stamp}:{caseId:string,stamp:string}){
  const {data,error}=useHandoffContext(caseId,stamp)
  const history=()=>{for(const id of ['case-log-actions','case-log-dialogue']){const node=document.getElementById(id);if(node instanceof HTMLDetailsElement)node.open=true}
    document.getElementById('case-log-actions')?.scrollIntoView({block:'center'})}
  return <HandoffContext data={data} error={error} onHistory={history}/>
}
