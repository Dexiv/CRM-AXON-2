import {useEffect,useRef,useState} from 'react'
import {getLocale,useLocale,setLocale} from '../i18n/locale'
import {api,ApiError} from '../api'
import {StayFields} from './StayFields'
import {InventoryCalendar} from './InventoryCalendar'
import {ct} from './calendarRules'
import {AvailabilityLanguage} from './Language'
import {Alternatives,PriceFlags,QuoteTile} from './Results'
import {localizedCount,tr} from './locale'
import type {Locale,TextKey} from './locale'
import {categoryState,dateLabel,holdLabels,initialStay,issueText,kgTime,lookupParams,nightLabel,nights,plural,safeSnapshot,sourceReason,stayIssue} from './rules'
import type {Alternative,Category,Hold,Snapshot,Stay} from './rules'
import './availability.css'

type Action={kind:'hold';category:Category}|{kind:'confirm'|'cancel';hold:Hold}
type Receipt={hold:Hold;duplicate:boolean;source:'local_demo'}
const stayText=(s:Stay,l:Locale)=>dateLabel(s.arrival,l)+' → '+dateLabel(s.departure,l)+' · '+localizedCount(l,nights(s),'night')
const err=(e:unknown,l:Locale)=>e instanceof ApiError?issueText(e.code,l):tr(l,'error')
function validEcho(r:Snapshot,q:Stay){return r.arrival===q.arrival&&r.departure===q.departure&&r.guests===Number(q.guests)}
/** Only transient, same-tab keys for retries with an uncertain response. No names, dates or amounts leave this browser. */
function pendingKey(scope:string,clear=false){try{if(clear){sessionStorage.removeItem(scope);return ''}const saved=sessionStorage.getItem(scope);if(saved)return saved;const id=crypto.randomUUID();sessionStorage.setItem(scope,id);return id}catch{return ''}}
export function Inventory({org,admin,member}:{org:string;admin:boolean;member:string}){
 const [q,setQ]=useState<Stay>(initialStay),[issue,setIssue]=useState<ReturnType<typeof stayIssue>>(null),[snapshot,setSnapshot]=useState<Snapshot|null>(null)
 const [fetching,setFetching]=useState(false),[sending,setSending]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[action,setAction]=useState<Action|null>(null)
 const locale=useLocale(),[adultsOnly,setAdultsOnly]=useState(false),[nearby,setNearby]=useState(false)
 const t=(key:TextKey)=>tr(locale,key)
 const [calendarRevision,setCalendarRevision]=useState(0)
 const [category,setCategory]=useState(''),[catalog,setCatalog]=useState<{code:string;label:string}[]>([])
 const generation=useRef(0),locked=useRef(false),alive=useRef(true),localKey=useRef({scope:'',id:''}),confirmRef=useRef<HTMLDialogElement>(null),opener=useRef<HTMLElement|null>(null)
 const base='/api/'+encodeURIComponent(org)+'/part1/inventory'
 async function read(stay=q,filter=category,flags={adultsOnly,nearby},l=locale){
   const problem=stayIssue(stay,undefined,l);setIssue(problem)
   const turn=++generation.current
   if(problem){setSnapshot(null);setFetching(false);document.getElementById('staff-stay-'+problem.field)?.focus();return}
   setFetching(true);setError('');setSnapshot(null)
   try{const value=await api<Snapshot>(base+'?'+lookupParams(stay,flags)+(filter?'&category='+encodeURIComponent(filter):''))
     if(!safeSnapshot(value)||!validEcho(value,stay))throw Error('unexpected payload')
     if(alive.current&&generation.current===turn){setSnapshot(value);if(!filter&&value.categories.length)setCatalog(value.categories.map(({code,label})=>({code,label})))}
   }catch(e){if(alive.current&&generation.current===turn)setError(err(e,getLocale()))}
   finally{if(alive.current&&generation.current===turn)setFetching(false)}
 }
 useEffect(()=>{alive.current=true;void read();return()=>{alive.current=false;generation.current++}},[org])
 // Keep date selection and verified data on a language change; refresh transient copy.
 useEffect(()=>{setIssue(i=>i?stayIssue(q,undefined,locale):null);setNotice('');setError('')},[locale])
 // A committed snapshot is never shown next to newly edited dates.
 function edit(v:Stay){++generation.current;setQ(v);setFetching(false);setSnapshot(null);setIssue(null);setNotice('');setError('')}
 function choose(a:Alternative){const next={arrival:a.arrival,departure:a.departure,guests:String(a.guests)};if(stayIssue(next,undefined,locale))return;setCategory(a.category);edit(next);void read(next,a.category);document.getElementById('staff-inv-search')?.focus()}
 function propose(next:Action,button:HTMLButtonElement){if(!admin||!snapshot?.can_manage||snapshot.source!=='local_demo'||sending)return;opener.current=button;setAction(next)}
 useEffect(()=>{if(action&&!confirmRef.current?.open)confirmRef.current?.showModal()},[action])
 function dismiss(){if(locked.current)return;confirmRef.current?.close();setAction(null);requestAnimationFrame(()=>{if(opener.current?.isConnected)opener.current.focus();else document.getElementById('staff-inv-search')?.focus()})}
 async function mutate(){
   if(!action||!snapshot||!admin||!snapshot.can_manage||snapshot.source!=='local_demo'||locked.current)return
   locked.current=true;setSending(true);setError('');setNotice('')
   const scope=action.kind==='hold'?'axon:local-option:v1:'+org+':'+member+':'+lookupParams(q)+':'+action.category.code:''
   if(action.kind==='hold'&&localKey.current.scope!==scope)localKey.current={scope,id:pendingKey(scope)||crypto.randomUUID()}
   const body=action.kind==='hold'?{action:'hold',arrival:q.arrival,departure:q.departure,guests:Number(q.guests),category:action.category.code,request_id:localKey.current.id}:{action:action.kind,hold_id:action.hold.id}
   let problem=''
   try{
     const receipt=await api<Receipt>(base+'/holds',body)
     if(!receipt?.hold?.id||receipt.source!=='local_demo')throw Error('missing receipt')
     if(scope){pendingKey(scope,true);localKey.current={scope:'',id:''}}
     if(alive.current)setNotice(action.kind==='hold'&&receipt.duplicate?tr(getLocale(),'repeatState')+tr(getLocale(),receipt.hold.state)+'.':tr(getLocale(),action.kind==='hold'?'heldCreated':action.kind==='confirm'?'heldConfirmed':'heldCancelled'))
   }catch(e){problem=err(e,getLocale())}
   finally{
     locked.current=false
     if(alive.current){setSending(false);dismiss();setCalendarRevision(n=>n+1);await read(q);if(problem&&alive.current)setError(problem)}
   }
 }
 const canManage=admin&&snapshot?.can_manage&&snapshot?.source==='local_demo'&&snapshot?.status!=='unknown'
 const categories=snapshot?.categories??[],currentHolds=snapshot?.holds??[]
 const totals=categories.reduce((a,c)=>a+(categoryState(c,Number(q.guests))==='free'?c.available_units:0),0)
 const count=categories.filter(c=>categoryState(c,Number(q.guests))==='free').length
 return <article className="inv inv-staff" lang={locale} aria-labelledby="inv-title">
  <header className="inv-hero"><div><span className="inv-kicker">{t('reception')}</span><h1 id="inv-title">{t('staffTitle')}</h1><p>{t('staffIntro')}</p><button type="button" className="inv-calendar-jump" onClick={()=>{const h=document.getElementById('calendar-title');h?.focus({preventScroll:true});h?.scrollIntoView({block:'start'})}}>{ct(locale,'jumpCalendar')}</button></div><span className="inv-seal" aria-hidden="true"><svg viewBox="0 0 66 64" width="60" height="58" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round"><path d="M8 43 20 28l6 6 14-20 18 29M13 43h41M13 48h41M21 53h25M33 25l7-11 7 11-5-3-4 4z"/><circle cx="18" cy="17" r="4.5"/></svg></span></header>
  <AvailabilityLanguage locale={locale} disabled={sending} onChange={setLocale}/>
  <section className="inv-panel" aria-labelledby="inv-filter-title"><div className="inv-heading"><div><span className="inv-kicker">{t('request')}</span><h2 id="inv-filter-title" tabIndex={-1}>{t('datesGuests')}</h2></div><span className="inv-zone">{t('bishkek')}</span></div>
  <form noValidate onSubmit={e=>{e.preventDefault();if(!sending){setNotice('');void read()}}}><StayFields locale={locale} id="staff-stay" stay={q} onChange={edit} issue={issue} disabled={sending}/>
   <PriceFlags locale={locale} adultsOnly={adultsOnly} nearby={nearby} disabled={sending} changeAdults={v=>{edit(q);setAdultsOnly(v)}} changeNearby={v=>{edit(q);setNearby(v)}}/><div className="inv-meta">{catalog.length>0?<label className="inv-filter-category">{t('staffCategory')}<select aria-label={t('staffCategory')} value={category} disabled={sending} onChange={e=>{setCategory(e.target.value);edit(q)}}><option value="">{t('allCategories')}</option>{catalog.map(c=><option value={c.code} key={c.code}>{c.label}</option>)}</select></label>:<span>{t('roomCount')}</span>}<button type="submit" className="inv-primary" id="staff-inv-search" disabled={sending||fetching}>{fetching?t('checking'):t('checkStaff')}</button></div></form></section>
  <p className="inv-live" role="status" aria-live="polite">{fetching?t('staffChecking'):notice||(!snapshot?'':snapshot.status==='unknown'?t('staffUnknown'):snapshot.status==='available'?(locale==='ru'?'Проверено. Подходящих категорий: ':locale==='ky'?'Текшерилди. Ылайыктуу бөлмө түрлөрү: ':'Checked. Suitable room types: ')+count+'.':t('noSuitable'))}</p>
  {error&&<p role="alert" className="inv-error">{error}</p>}
  {snapshot?<section className="inv-panel" aria-labelledby="staff-inv-result"><div className="inv-heading"><div><span className="inv-kicker">{t('results')}</span><h2 id="staff-inv-result">{snapshot.status==='unknown'?t('unknownAvailability'):totals>0?(locale==='ru'?'Свободно на весь срок: ':locale==='ky'?'Бүт мөөнөткө бош: ':'Free for entire stay: ')+localizedCount(locale,totals,'room'):t('noSuitable')}</h2></div><span className={'inv-badge '+(snapshot.source==='local_demo'?'sand':'neutral')}>{snapshot.source==='local_demo'?t('localInventory'):snapshot.source==='pms_snapshot'?t('pms'):t('noSource')}</span></div>
    <p className="inv-muted">{stayText(q,locale)} · {localizedCount(locale,Number(q.guests),'guest')}. {t('checked')}{kgTime(snapshot.checked_at,locale)}.{snapshot.source==='pms_snapshot'&&' '+t('asOf')+kgTime(snapshot.data_as_of??null,locale)+'.'}</p>
    {snapshot.status==='unknown'?<div className="inv-empty">{sourceReason(snapshot,locale)}</div>:<><div className="inv-category-grid">{categories.map(c=>{
      const state=categoryState(c,Number(q.guests));return <article className={'inv-category tone-'+state} key={c.code}><div className="inv-card-top"><span className="inv-kicker">{t('category')}</span><span className={'inv-dot '+state} aria-hidden="true"/></div><h3>{c.label}</h3><small>{locale==='ru'?'До '+c.capacity+' '+plural(c.capacity,'гостя','гостей','гостей')+' в номере':locale==='ky'?c.capacity+' конокко чейин':'Up to '+localizedCount(locale,c.capacity,'guest')}</small><p>{state==='capacity'?t('tooSmall'):state==='free'?localizedCount(locale,c.available_units,'free'):t('noRoom')}</p>{snapshot.source==='local_demo'&&state==='free'&&<QuoteTile quote={snapshot.quotes?.find(q=>q.category===c.code)} locale={locale} source={snapshot.price_scope==='local_demo'?snapshot.source:'none'} adultsOnly={adultsOnly} duration={nights(q)}/>} {state==='free'&&canManage&&<button type="button" className="inv-secondary" disabled={sending} aria-label={t('hold15')+': '+c.label} onClick={e=>propose({kind:'hold',category:c},e.currentTarget)}>{t('hold15')}</button>}</article>
    })}</div><p className="inv-footnote">{snapshot.source==='pms_snapshot'?t('snapshotNote'):t('demoNote')}</p>{snapshot.source==='local_demo'&&adultsOnly&&<p className="inv-footnote">{t('priceNote')}</p>}<Alternatives priceScope={snapshot.price_scope} alternatives={snapshot.alternatives} stay={q} locale={locale} source={snapshot.source} adultsOnly={adultsOnly} nearby={nearby} choose={choose}/></>}
    {canManage&&<section className="inv-holds" aria-labelledby="inv-holds-title"><div className="inv-heading"><div><span className="inv-kicker">{t('shift')}</span><h3 id="inv-holds-title">{t('holds')}</h3></div><span className="inv-count" aria-label={snapshot.holds_truncated?t('truncated'):undefined}>{currentHolds.length}{snapshot.holds_truncated?'+':''}</span></div>
    {currentHolds.length===0?<p className="inv-muted">{t('noHolds')}</p>:<ul>{currentHolds.map(h=><li key={h.id}><div><strong>{categories.find(c=>c.code===h.category)?.label??h.category} · {h.unit}</strong><small>{dateLabel(h.arrival,locale)} → {dateLabel(h.departure,locale)} · {t(h.state)}{h.state==='held'?' · '+kgTime(h.expires_at,locale):''}</small></div>{(h.state==='held'||h.state==='confirmed')&&<div className="inv-buttons">{h.state==='held'&&<button type="button" className="inv-secondary" disabled={sending} onClick={e=>propose({kind:'confirm',hold:h},e.currentTarget)}>{t('confirm')}</button>}<button type="button" className="inv-secondary" disabled={sending} onClick={e=>propose({kind:'cancel',hold:h},e.currentTarget)}>{t('release')}</button></div>}</li>)}</ul>}</section>}
  </section>:!fetching&&!error&&<div className="inv-empty">{t('pressSearch')}</div>}
  <InventoryCalendar key={org+':'+member} org={org} member={member} admin={admin} revision={calendarRevision} onChanged={()=>{if(snapshot)void read(q)}}/>
  {action&&<dialog className="inv-dialog" ref={confirmRef} aria-labelledby="inv-action-title" onCancel={e=>{e.preventDefault();dismiss()}}><span className="inv-kicker">{t('localOnly')}</span><h2 id="inv-action-title">{action.kind==='hold'?t('confirmHold'):action.kind==='confirm'?t('confirmBooking'):t('cancelHold')}</h2><p>{action.kind==='hold'?action.category.label+' · '+stayText(q,locale)+'. '+t('holdDuration'):action.hold.unit+' · '+dateLabel(action.hold.arrival,locale)+' → '+dateLabel(action.hold.departure,locale)+'.'}</p><p className="inv-muted">{t('localWarning')}</p><div className="inv-buttons"><button type="button" autoFocus className="inv-secondary" disabled={sending} onClick={dismiss}>{t('back')}</button><button type="button" className="inv-primary" disabled={sending} onClick={()=>void mutate()}>{sending?t('saving'):action.kind==='hold'?t('hold'):action.kind==='confirm'?t('confirmLocal'):t('releaseLocal')}</button></div></dialog>}
 </article>
}

