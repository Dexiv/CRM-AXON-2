import {useEffect,useRef,useState} from 'react'
import {api,ApiError} from '../api'
import {formatLocale,getLocale,useLocale} from '../i18n/locale'
import {StayFields} from './StayFields'
import {dateLabel,hotelToday,issueText,kgTime,stayIssue} from './rules'
import {localizedCount,tr} from './locale'
import type {Locale} from './locale'
import {activeHold,calendarParams,calendarRange,ct,editOf,filteredHistory,moveRange,rangeDates,rescheduleBody,rescheduleScope,safeCalendar,sameEdit,spanOf} from './calendarRules'
import type {CalendarDay,CalendarResponse,DayCategory,HistoryFilter,LedgerHold,NightState,Period,ReservationEdit,CalendarKey} from './calendarRules'
import './calendar.css'

type Props={org:string;member:string;admin:boolean;revision:number;onChanged:()=>void}
type Action={kind:'reschedule'|'confirm'|'cancel';hold:LedgerHold}
type Receipt={source:'local_demo';duplicate:boolean;hold:LedgerHold}
const historyFilters:HistoryFilter[]=['active','all','held','confirmed','cancelled','expired']
const glyphs:Record<NightState,string>={free:'✓',held:'◷',confirmed:'●',out_of_service:'—'}
const legendStates:NightState[]=['free','held','confirmed','out_of_service']
const dayHeader=(day:string,l:Locale)=>new Intl.DateTimeFormat(formatLocale(l),{weekday:'short',day:'2-digit',month:'short',timeZone:'UTC'}).format(new Date(day+'T00:00:00Z'))
function getKey(scope:string,fallback:Map<string,string>){
 try{const existing=sessionStorage.getItem(scope);if(existing)return existing;const id=crypto.randomUUID();sessionStorage.setItem(scope,id);return id}catch{const id=fallback.get(scope)??crypto.randomUUID();fallback.set(scope,id);return id}
}
function clearKey(scope:string,fallback:Map<string,string>){fallback.delete(scope);try{sessionStorage.removeItem(scope)}catch{/* private browsing */}}
function actionError(e:unknown,l:Locale,kind:Action['kind']){
 if(e instanceof ApiError){
  if(e.code==='inventory_unavailable'&&kind==='reschedule')return ct(l,'conflict')
  if(['inventory_hold_changed','inventory_hold_closed','inventory_hold_expired'].includes(e.code))return ct(l,'changed')
  if(e.code==='inventory_no_change')return ct(l,'unchanged')
  return issueText(e.code,l)
 }
 return ct(l,'unsure')
}
function CountCell({data:d,locale:l}:{data:DayCategory;locale:Locale}){
 const t=(key:CalendarKey)=>ct(l,key)
 const accessible=[t('free')+': '+d.free_units,t('inService')+': '+d.in_service_units,t('held')+': '+d.held_units,t('confirmed')+': '+d.confirmed_units,t('out_of_service')+': '+d.out_of_service_units].join('; ')
 return <div className={'cal-count '+(d.in_service_units===0?'out_of_service':d.free_units===0?'full':'free')}>
 <span className="inv-sr">{accessible}</span><strong aria-hidden="true">{d.in_service_units===0?'—':d.free_units+' / '+d.in_service_units}</strong>
 <span className="cal-subcounts" aria-hidden="true"><span>◷{d.held_units}</span><span>●{d.confirmed_units}</span>{d.out_of_service_units>0&&<span>—{d.out_of_service_units}</span>}</span>
 </div>
}
function Legend({locale:l}:{locale:Locale}){return <ul className="cal-legend">{legendStates.map(s=><li key={s}><span className={'cal-mark '+s} aria-hidden="true">{glyphs[s]}</span>{ct(l,s)}</li>)}</ul>}
function CalendarGrid({data,locale:l,manage}:{data:CalendarResponse;locale:Locale;manage:boolean}){
 const categories=data.days[0]?.categories??[]
 return <><p id="calendar-scroll-hint" className="inv-muted">{ct(l,'scroll')}</p>
 <div className="cal-scroll" role="region" aria-label={ct(l,'grid')} aria-describedby="calendar-scroll-hint" tabIndex={0}>
 <table className="cal-table"><caption className="inv-sr">{ct(l,'title')}</caption><thead><tr><th scope="col">{ct(l,'room')}</th>{data.days.map(d=><th scope="col" key={d.date}><time dateTime={d.date}>{dayHeader(d.date,l)}</time></th>)}</tr></thead>
 <tbody>{manage?data.units.map(u=><tr key={u.code}><th scope="row"><strong>{u.code}</strong><small>{categories.find(c=>c.code===u.category)?.label??u.category}</small></th>{u.nights.map(n=><td key={n.date} data-state={n.state}><span className={'cal-night '+n.state} title={ct(l,n.state)}><span aria-hidden="true">{glyphs[n.state]}</span><span className="inv-sr">{ct(l,n.state)}</span></span></td>)}</tr>):categories.map(c=><tr key={c.code}><th scope="row"><strong>{c.label}</strong><small>{localizedCount(l,c.total_units,'room')}</small></th>{data.days.map(d=><td key={d.date}><CountCell data={d.categories.find(k=>k.code===c.code)!} locale={l}/></td>)}</tr>)}</tbody></table>
 </div></>
}
function CalendarList({days,locale:l}:{days:CalendarDay[];locale:Locale}){
 const t=(key:CalendarKey)=>ct(l,key)
 return <div className="cal-day-list">{days.map(d=><article key={d.date}><h4><time dateTime={d.date}>{dayHeader(d.date,l)}</time></h4><ul>{d.categories.map(c=><li key={c.code}><div><strong>{c.label}</strong><small>{c.in_service_units?localizedCount(l,c.free_units,'free')+' / '+c.in_service_units+' '+t('inService').toLowerCase():t('noService')}</small></div><CountCell data={c} locale={l}/></li>)}</ul></article>)}</div>
}
export function InventoryCalendar({org,member,admin,revision,onChanged}:Props){
 const locale=useLocale(),t=(key:CalendarKey)=>ct(locale,key)
 const [start,setStart]=useState(hotelToday),[windowLength,setWindowLength]=useState(14),[category,setCategory]=useState('')
 const range=calendarRange(start,windowLength)
 const [catalog,setCatalog]=useState<{code:string;label:string}[]>([]),[value,setValue]=useState<CalendarResponse|null>(null)
 const [loading,setLoading]=useState(true),[error,setError]=useState(false),[message,setMessage]=useState('')
 const [view,setView]=useState<'grid'|'list'>('grid'),[filter,setFilter]=useState<HistoryFilter>('active')
 const [action,setAction]=useState<Action|null>(null),[edit,setEdit]=useState<ReservationEdit|null>(null),[sending,setSending]=useState(false),[mutationError,setMutationError]=useState('')
 const [issue,setIssue]=useState<ReturnType<typeof stayIssue>>(null),[stale,setStale]=useState(false)
 const generation=useRef(0),alive=useRef(true),locked=useRef(false),keys=useRef(new Map<string,string>())
 const dialog=useRef<HTMLDialogElement>(null),opener=useRef<HTMLElement|null>(null),refreshButton=useRef<HTMLButtonElement>(null),heading=useRef<HTMLHeadingElement>(null),backButton=useRef<HTMLButtonElement>(null)
 const base='/api/'+encodeURIComponent(org)+'/part1/inventory'
 async function read(r:Period=range,c=category){
  const turn=++generation.current;setLoading(true);setValue(null);setError(false)
  if(!rangeDates(r).length){setLoading(false);setError(true);return}
  try{
   const data=await api<CalendarResponse>(base+'/calendar?'+calendarParams(r,c))
   if(!safeCalendar(data,r,c,admin))throw Error('invalid calendar')
   if(alive.current&&generation.current===turn){setValue(data);if(!c&&data.status==='known')setCatalog(data.days[0]?.categories.map(({code,label})=>({code,label}))??[])}
  }catch{if(alive.current&&generation.current===turn)setError(true)}
  finally{if(alive.current&&generation.current===turn)setLoading(false)}
 }
 useEffect(()=>{alive.current=true;void read();return()=>{alive.current=false;generation.current++}},[org,member,admin,start,windowLength,category,revision])
 useEffect(()=>{if(action&&!dialog.current?.open){dialog.current?.showModal();backButton.current?.focus({preventScroll:true})}},[action])
 useEffect(()=>{setMessage('');if(issue&&edit)setIssue(stayIssue(edit,undefined,locale))},[locale])
 const manage=admin&&value?.status==='known'&&value.can_manage&&value.source==='local_demo'
 const active=manage?filteredHistory(value.history,filter):[]
 const hasRows=value?.status==='known'&&!!value.days[0]?.categories.length
 const anomaly=value?.status==='known'&&value.days.some(d=>d.categories.some(c=>(c.out_of_service_active_holds??0)>0))
 function resetCalendar(){generation.current++;setValue(null);setError(false);setLoading(true);setMessage('')}
 function changeStart(s:string){if(s!==start){resetCalendar();setStart(s)}}
 function step(dir:-1|1){if(rangeDates(range).length)changeStart(moveRange(range,dir).arrival)}
 function show(kind:Action['kind'],hold:LedgerHold,button:HTMLButtonElement){
  if(!manage||!activeHold(hold)||locked.current)return
  opener.current=button;setAction({kind,hold});setEdit(editOf(hold));setMutationError('');setIssue(null);setStale(false)
 }
 function dismiss(){
  if(locked.current)return
  dialog.current?.close();setAction(null);setEdit(null);setIssue(null);setMutationError('');setStale(false)
  requestAnimationFrame(()=>{const button=opener.current;if(button?.isConnected&&!button.hasAttribute('disabled'))button.focus({preventScroll:true});else heading.current?.focus({preventScroll:true})})
 }
 function updateEdit(v:ReservationEdit){setEdit(v);setIssue(null);setMutationError('')}
 async function mutate(){
  if(!action||!edit||!admin||locked.current||stale)return
  const h=action.hold
  let body:object,scope=''
  if(action.kind==='reschedule'){
   const problem=stayIssue(edit,undefined,locale);setIssue(problem)
   if(problem){document.getElementById('calendar-edit-'+problem.field)?.focus();return}
   if(sameEdit(h,edit))return
   scope=rescheduleScope(org,member,h,edit)
   const b=rescheduleBody(h,edit,getKey(scope,keys.current));if(!b)return;body=b
  }else body={action:action.kind,hold_id:h.id}
  locked.current=true;setSending(true);setMutationError('');setMessage('')
  let success=false
  try{
   const r=await api<Receipt>(base+'/holds',body)
   if(r?.source!=='local_demo'||!r.hold?.id||typeof r.duplicate!=='boolean')throw Error('uncertain receipt')
   if(scope)clearKey(scope,keys.current)
   success=true
   if(alive.current)setMessage(r.duplicate?ct(getLocale(),'repeated'):action.kind==='reschedule'?ct(getLocale(),'moved'):tr(getLocale(),action.kind==='confirm'?'heldConfirmed':'heldCancelled'))
  }catch(e){
   if(alive.current){
    setMutationError(actionError(e,getLocale(),action.kind))
    if(e instanceof ApiError&&['inventory_hold_changed','inventory_hold_closed','inventory_hold_expired'].includes(e.code))setStale(true)
   }
  }finally{
   locked.current=false;if(alive.current){setSending(false);if(success){opener.current=null;dismiss()}await read();onChanged()}
  }
 }
 const periodText=rangeDates(range).length?dateLabel(range.arrival,locale)+' → '+dateLabel(range.departure,locale)+' · '+localizedCount(locale,spanOf(range),'night'):'—'
 const categoryName=(code:string)=>catalog.find(c=>c.code===code)?.label??value?.days[0]?.categories.find(c=>c.code===code)?.label??code
 return <section className="inv-panel inv-calendar" aria-labelledby="calendar-title">
 <div className="inv-heading"><div><span className="inv-kicker">{t('calendarKicker')}</span><h2 ref={heading} tabIndex={-1} id="calendar-title">{t('title')}</h2></div><div className="cal-heading-actions">{value?.source==='local_demo'&&<span className="inv-badge neutral">{t('local')}</span>}<button type="button" className="inv-secondary" onClick={()=>{const h=document.getElementById('inv-filter-title');h?.focus({preventScroll:true});h?.scrollIntoView({block:'start'})}}>{t('jumpSearch')}</button></div></div>
 <p className="inv-muted">{t('intro')}</p>
 <div className="cal-toolbar">
 <label htmlFor="calendar-start">{t('start')}<input id="calendar-start" type="date" value={start} disabled={sending} onChange={e=>changeStart(e.target.value)}/></label>
 <label htmlFor="calendar-window">{t('window')}<select id="calendar-window" value={windowLength} disabled={sending} onChange={e=>{resetCalendar();setWindowLength(+e.target.value)}}>{[7,14,30].map(n=><option key={n} value={n}>{localizedCount(locale,n,'night')}</option>)}</select></label>
 <label htmlFor="calendar-type">{t('filter')}<select id="calendar-type" value={category} disabled={sending} onChange={e=>{resetCalendar();setCategory(e.target.value)}}><option value="">{tr(locale,'allCategories')}</option>{catalog.map(c=><option key={c.code} value={c.code}>{c.label}</option>)}</select></label>
 <div className="cal-nav"><button type="button" className="inv-secondary" aria-label={t('previous')} disabled={sending||!rangeDates(range).length} onClick={()=>step(-1)}>〈</button><button type="button" className="inv-secondary" disabled={sending} onClick={()=>changeStart(hotelToday())}>{t('today')}</button><button type="button" className="inv-secondary" aria-label={t('next')} disabled={sending||!rangeDates(range).length} onClick={()=>step(1)}>〉</button></div>
 <button type="button" ref={refreshButton} className="inv-secondary cal-refresh" disabled={sending||loading} onClick={()=>{setMessage('');void read()}}>{t('refresh')}</button>
 </div>
 <div className="cal-period"><strong>{periodText}</strong>{value?.status==='known'&&<small>{tr(locale,'checked')}{kgTime(value.checked_at,locale)}</small>}</div>
 <p className="cal-live" role="status">{loading?tr(locale,'checking'):message}</p>
 {error&&<p className="inv-error" role="alert">{t('invalid')} {t('unknown')}</p>}
 {value?.status==='unknown'&&<div className="inv-empty"><strong>{value.reason==='no_source'?t('sourceNone'):t('unknown')}</strong>{value.reason==='no_source'&&<p>{t('unknown')}</p>}{value.reason==='outside_horizon'&&value.horizon&&<p>{t('outside')} {dateLabel(value.horizon.start,locale)} → {dateLabel(value.horizon.end,locale)}.</p>}</div>}
 {value?.status==='known'&&<>{anomaly&&<p className="cal-anomaly" role="status">{t('anomaly')}</p>}{!manage&&<p className="inv-muted cal-role">{t('employee')}</p>}
 {hasRows?<><div className="cal-view-switch" role="group" aria-label={t('title')}><button type="button" className="inv-secondary" aria-pressed={view==='grid'} onClick={()=>setView('grid')}>{t('grid')}</button><button type="button" className="inv-secondary" aria-pressed={view==='list'} onClick={()=>setView('list')}>{t('list')}</button></div>
 <Legend locale={locale}/>
 {view==='grid'?<CalendarGrid data={value} locale={locale} manage={!!manage}/>:<CalendarList days={value.days} locale={locale}/>}
 </>:<p className="inv-empty">{t('noRows')}</p>}
 <p className="inv-footnote">{t('demoWarning')} {t('planNote')} {tr(locale,'demoNote')}</p>
 {manage&&<section className="cal-history" aria-labelledby="calendar-history-title">
 <div className="inv-heading"><div><span className="inv-kicker">{tr(locale,'shift')}</span><h3 id="calendar-history-title">{t('history')}</h3></div><label htmlFor="calendar-history-filter">{t('historyFilter')}<select id="calendar-history-filter" value={filter} onChange={e=>setFilter(e.target.value as HistoryFilter)}>{historyFilters.map(f=><option key={f} value={f}>{t(f)}</option>)}</select></label></div>
 {value.history_truncated&&<p className="inv-muted">{t('historyLimit')}</p>}
 {!active.length?<p className="inv-muted">{t('historyEmpty')}</p>:<ul className="cal-history-rows">{active.map(h=><li key={h.id} data-hold-id={h.id} data-state={h.state}>
   <div className="cal-history-info"><strong>{categoryName(h.category)} · {h.unit}</strong><small>{h.arrival} → {h.departure} · {localizedCount(locale,h.guests,'guest')}</small>
   <span className={'cal-history-status '+h.state}>{t(h.state)}</span>{h.state==='held'&&<small>{t('deadline')} {kgTime(h.expires_at,locale)}</small>}
   {h.replaced_by_id&&<small className="cal-linked">{t('replaced')} · #{h.replaced_by_id.slice(-8)}</small>}{h.replaces_id&&<small className="cal-linked">{t('fromReserve')} · #{h.replaces_id.slice(-8)}</small>}<small>#{h.id.slice(-8)} · {kgTime(h.created_at,locale)}</small></div>
   {activeHold(h)&&h.arrival<hotelToday()&&<p className="inv-muted">{t('pastRecord')}</p>}{activeHold(h)&&h.arrival>=hotelToday()&&<div className="cal-history-actions">{h.state==='held'&&<button type="button" className="inv-secondary" disabled={sending} onClick={e=>show('confirm',h,e.currentTarget)}>{t('confirmNow')}</button>}<button type="button" className="inv-secondary" disabled={sending} onClick={e=>show('reschedule',h,e.currentTarget)}>{t('reschedule')}</button><button type="button" className="inv-secondary" disabled={sending} onClick={e=>show('cancel',h,e.currentTarget)}>{t('releaseNow')}</button></div>}
 </li>)}</ul>}
 <details className="cal-event-history"><summary>{t('events')}</summary><p className="inv-muted">{t('eventsScope')}</p>{value.events_truncated&&<p className="inv-muted">{t('eventsLimit')}</p>}
 {value.events?.length?<ul>{value.events.map((event,index)=><li key={event.hold_id+event.created_at+index}><strong>{t(('event_'+event.action) as CalendarKey)} · #{event.hold_id.slice(-8)}</strong><small>{kgTime(event.created_at,locale)}</small>{event.action==='reschedule'&&event.before&&event.after&&<small>{event.before.unit} · {event.before.arrival} → {event.before.departure} ⇒ {event.after.unit} · {event.after.arrival} → {event.after.departure}</small>}</li>)}</ul>:<p className="inv-muted">{t('eventsEmpty')}</p>}</details>
 </section>}</>}
 {action&&edit&&<dialog ref={dialog} className="inv-dialog cal-dialog" aria-labelledby="calendar-action-title" onCancel={e=>{e.preventDefault();dismiss()}}><form noValidate onSubmit={e=>{e.preventDefault();void mutate()}}>
  <span className="inv-kicker">{tr(locale,'localOnly')}</span><h2 id="calendar-action-title">{t(action.kind==='reschedule'?'moveTitle':action.kind==='confirm'?'confirmTitle':'releaseTitle')}</h2>
  <div className="cal-original"><small>{t('before')}</small><strong>{categoryName(action.hold.category)} · {action.hold.unit}</strong><span>{action.hold.arrival} → {action.hold.departure} · {localizedCount(locale,action.hold.guests,'guest')}</span><span className={'cal-history-status '+action.hold.state}>{t(action.hold.state)}</span></div>
  {action.kind==='reschedule'&&<><h3>{t('after')}</h3><StayFields locale={locale} id="calendar-edit" stay={edit} onChange={s=>updateEdit({...edit,...s})} issue={issue} disabled={sending||stale}/>
    <label htmlFor="calendar-edit-category">{tr(locale,'staffCategory')}<select id="calendar-edit-category" value={edit.category} disabled={sending||stale} onChange={e=>updateEdit({...edit,category:e.target.value})}>{(catalog.length?catalog:[{code:action.hold.category,label:categoryName(action.hold.category)}]).map(c=><option key={c.code} value={c.code}>{c.label}</option>)}</select></label>
    <p className="inv-muted">{t('transferHelp')}</p>{sameEdit(action.hold,edit)&&<p className="inv-muted">{t('unchanged')}</p>}</>}
  <p className="inv-muted">{t('demoWarning')}</p>{mutationError&&<p role="alert" className="inv-error">{mutationError}</p>}
  <div className="inv-buttons"><button type="button" ref={backButton} className="inv-secondary" disabled={sending} onClick={dismiss}>{tr(locale,'back')}</button><button type="submit" className="inv-primary" disabled={sending||stale||(action.kind==='reschedule'&&sameEdit(action.hold,edit))}>{sending?tr(locale,'saving'):t(action.kind==='reschedule'?'moveNow':action.kind==='confirm'?'confirmNow':'releaseNow')}</button></div>
 </form></dialog>}
 </section>
}

