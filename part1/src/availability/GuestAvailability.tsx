import {useEffect,useRef,useState} from 'react'
import {getLocale,useLocale,setLocale} from '../i18n/locale'
import {api} from '../api'
import {initialStay,kgTime,nights,safePreview,stayIssue} from './rules'
import type {Alternative,Preview,Stay} from './rules'
import {StayFields} from './StayFields'
import {AvailabilityLanguage} from './Language'
import {Alternatives,PriceFlags,QuoteTile,roomTypes} from './Results'
import {example,localizedCount,tr} from './locale'
import type {Locale} from './locale'
import {recoveryText,verifiedPolicy} from './quoteRecovery'
import type {RatePreference} from './quoteRecovery'
import './availability.css'

type Query={arrival:string;departure:string;guests:number;category:string|null;adults_only:boolean;nearby:boolean;rate_preference?:RatePreference}
const faqSamples={ru:['Когда заезд?','Где находится кафе?'],ky:['Мейманканага качан кирсе болот?','Кафе кайда жайгашкан?'],en:['What time is check in?','Where is the cafe?']}
const faqGroup={ru:'Примеры вопросов по справочнику',ky:'Маалымдама суроолорунун үлгүсү',en:'Example fact sheet questions'}
const continuation={ru:'Уточнить ответ',ky:'Жоопту тактоо',en:'Continue question'}
const contextHint={ru:'Сервер учтёт уточнённые данные предыдущего запроса. Для новой поездки нажмите «Новый вопрос».',ky:'Сервер мурунку такталган маалыматтарды эске алат. Жаңы сапар үчүн «Жаңы суроо» басыңыз.',en:'The server will use verified details from the previous question. Use New question for a different stay.'}
const fresh={ru:'Новый вопрос',ky:'Жаңы суроо',en:'New question'}
const transfer={ru:'Передать текущий чат сотруднику',ky:'Учурдагы чатты кызматкерге берүү',en:'Pass current chat to staff'}
const transferScope={ru:'Передаётся только текущая переписка, не эта справочная форма. Не отправляйте личные данные в поле проверки.',ky:'Учурдагы кат алышуу гана берилет, бул форма эмес. Текшерүү талаасына жеке маалыматтарды жазбаңыз.',en:'Only the current conversation is handed off, not this checker. Do not enter personal data in the form.'}
const failedTransfer={ru:'Не удалось подтвердить передачу текущего чата.',ky:'Чатты өткөрүп берүү ырасталган жок.',en:'Could not confirm the chat handoff.'}
const doneTransfer={ru:'Текущий чат передан сотруднику.',ky:'Учурдагы чат кызматкерге өткөрүлдү.',en:'Current chat handed off to staff.'}
/** The concierge preview is a read-only local tool. It cannot create a reservation, contact a hotel or expose private stock identifiers. */
export function GuestAvailability({org,onHandoff,openQuestion=0,initialDraft}:{org:string;onHandoff?:()=>Promise<boolean>;openQuestion?:number;initialDraft?:string}){
 const [mode,switchMode]=useState<'dates'|'question'>('dates'),[stay,setStay]=useState<Stay>(initialStay),[category,setCategory]=useState(''),[text,setText]=useState('')
 const locale=useLocale(),[adultsOnly,setAdultsOnly]=useState(false),[nearby,setNearby]=useState(false),[preference,setPreference]=useState<RatePreference>('any')
 const [issue,setIssue]=useState<ReturnType<typeof stayIssue>>(null),[problem,setProblem]=useState(''),[loading,setLoading]=useState(false),[result,setResult]=useState<Preview|null>(null)
 const [context,setContext]=useState<string|null>(null),[open,setOpen]=useState(false),[transferStatus,setTransferStatus]=useState(''),[transferring,setTransferring]=useState(false)
 const seq=useRef(0),processing=useRef(false),detailsEl=useRef<HTMLDetailsElement>(null),appliedDraft=useRef(false)
 const t=(key:Parameters<typeof tr>[1])=>tr(locale,key)
 function invalidate(clearContext=true){seq.current++;processing.current=false;setLoading(false);setIssue(null);setProblem('');setResult(null);setTransferStatus('');if(clearContext)setContext(null)}
 useEffect(()=>()=>{++seq.current;processing.current=false},[org])
 // Responses are generated in the requested language. Keep fields and text but
 // discard the old localized answer/context when another shared locale is selected.
 useEffect(()=>{invalidate()},[locale])
 useEffect(()=>{if(!openQuestion&&(!initialDraft||appliedDraft.current))return;if(initialDraft&&!appliedDraft.current){appliedDraft.current=true;setText(initialDraft.slice(0,500))}invalidate();switchMode('question');if(detailsEl.current)detailsEl.current.open=true;setOpen(true);requestAnimationFrame(()=>document.getElementById('inv-question')?.focus())},[openQuestion,initialDraft])
 const query=(s:Stay,c:string,a:boolean,n:boolean,p=preference):Query=>({arrival:s.arrival,departure:s.departure,guests:Number(s.guests),category:c||null,adults_only:a,nearby:n,...(p==='standard'?{rate_preference:p}:{})})
 async function request(payload:{query:Query}|{text:string;context_token?:string},requestedLocale=locale){
   if(processing.current)return
   const turn=++seq.current;processing.current=true;setLoading(true);setResult(null);setProblem('')
   try{
     const r=await api<Preview>('/api/'+encodeURIComponent(org)+'/part1/availability/ask',{profile:'hotel',language:requestedLocale,...payload})
     if(!safePreview(r))throw Error('unexpected response')
     if(turn===seq.current)setResult(r)
   }catch{if(turn===seq.current)setProblem(tr(requestedLocale,'guestFailure'))}
   finally{if(turn===seq.current){processing.current=false;setLoading(false)}}
 }
 async function submit(){
   if(processing.current)return
   if(mode==='dates'){
    const invalid=stayIssue(stay,undefined,locale);setIssue(invalid)
    if(invalid){document.getElementById('guest-stay-'+invalid.field)?.focus();return}
    await request({query:query(stay,category,adultsOnly,nearby)})
   }else{
    const question=text.trim()
    if(!question){setProblem(t('askEmpty'));document.getElementById('inv-question')?.focus();return}
    await request({text:question,...(context?{context_token:context}:{})})
   }
 }
 const details=result?.details
 const visibleStay=details?{arrival:details.arrival,departure:details.departure,guests:String(details.guests)}:stay
 const resultAdults=mode==='dates'?adultsOnly:details?.adults_only===true
 const resultNearby=mode==='dates'?nearby:details?.nearby===true
 const resultPreference=mode==='dates'?preference:details?.rate_preference==='standard'?'standard':'any'
 function choose(a:Alternative){
    const next={arrival:a.arrival,departure:a.departure,guests:String(a.guests)}
    if(stayIssue(next,undefined,locale))return
    invalidate();switchMode('dates');setStay(next);setCategory(a.category);setAdultsOnly(resultAdults);setNearby(resultNearby);setPreference(resultPreference)
    document.querySelector<HTMLButtonElement>('.inv-public .inv-primary')?.focus()
    void request({query:query(next,a.category,resultAdults,resultNearby,resultPreference)})
 }
 function continueQuestion(){
    const token=result?.context_token
    if(typeof token!=='string'||token.length<1||token.length>8192)return
    invalidate(false);setContext(token);switchMode('question');setText('')
    requestAnimationFrame(()=>document.getElementById('inv-question')?.focus())
 }
 async function handoff(){
    if(!onHandoff||transferring)return
    setTransferring(true)
    try{setTransferStatus(await onHandoff()?doneTransfer[getLocale()]:failedTransfer[getLocale()])}
    catch{setTransferStatus(failedTransfer[getLocale()])}
    finally{setTransferring(false)}
 }
 return <details ref={detailsEl} lang={locale} className="inv inv-public" onToggle={e=>{const next=e.currentTarget.open;setOpen(next);if(!next)invalidate()}}><summary><span className="inv-calendar-mark" aria-hidden="true"><svg viewBox="0 0 24 24" width="23" height="23" fill="none" stroke="currentColor" strokeWidth="1.7"><rect x="3.5" y="5" width="17" height="16" rx="3"/><path d="M7.5 3v4m9-4v4M4 10h16m-12 5h3"/></svg></span><span><strong>{t('publicTitle')}</strong><small>{t('demoScope')}</small></span><span className="inv-chevron" aria-hidden="true">⌄</span></summary>
 {open&&<div className="inv-public-body"><AvailabilityLanguage locale={locale} onChange={setLocale}/><p>{t('publicIntro')}</p>
 <div className="inv-mode" role="group" aria-label={t('method')}><button type="button" aria-pressed={mode==='dates'} onClick={()=>{if(mode!=='dates'){invalidate();switchMode('dates')}}}>{t('dates')}</button><button type="button" aria-pressed={mode==='question'} onClick={()=>{if(mode!=='question'){invalidate();switchMode('question')}}}>{t('questionMode')}</button></div>
 <form noValidate onSubmit={e=>{e.preventDefault();void submit()}}>
 {mode==='dates'?<><StayFields id="guest-stay" locale={locale} stay={stay} onChange={v=>{invalidate();setStay(v)}} issue={issue}/><label className="inv-field" htmlFor="inv-guest-category">{t('category')}<select id="inv-guest-category" value={category} onChange={e=>{invalidate();setCategory(e.target.value)}}><option value="">{t('allCategories')}</option>{Object.entries(roomTypes).map(([c,label])=><option key={c} value={c}>{label}</option>)}</select></label>
 <PriceFlags locale={locale} adultsOnly={adultsOnly} nearby={nearby} changeAdults={v=>{invalidate();setAdultsOnly(v)}} changeNearby={v=>{invalidate();setNearby(v)}}/><label className="quote-guidance-pref"><input type="checkbox" checked={preference==='standard'} onChange={e=>{invalidate();setPreference(e.target.checked?'standard':'any')}}/>{recoveryText(locale,'preference')}</label></>:
 <>{!context&&<div className="inv-faq-samples" role="group" aria-label={faqGroup[locale]}>{faqSamples[locale].map(prompt=><button type="button" className="inv-secondary" key={prompt} onClick={()=>{invalidate();setText(prompt);document.getElementById('inv-question')?.focus()}}>{prompt}</button>)}</div>}{context&&<div className="inv-context"><p>{contextHint[locale]}</p><button type="button" className="inv-secondary" onClick={()=>{invalidate();setText('')}}>{fresh[locale]}</button></div>}<label className="inv-field" htmlFor="inv-question">{t('question')}<textarea id="inv-question" rows={3} maxLength={500} aria-describedby="inv-question-hint" value={text} onChange={e=>{invalidate(false);setText(e.target.value)}} placeholder={example(locale,stay.arrival,stay.departure)}/><small id="inv-question-hint">{t('questionHint')}</small></label></>}
 <div className="inv-meta"><span>{t('nothingSent')}</span><button className="inv-primary" type="submit" disabled={loading}>{loading?t('checking'):t('checkDemo')}</button></div></form>
 <p className={'inv-live'+(result?' inv-sr':'')} role="status">{loading?t('checkingDemo'):result?t(result.decision):''}</p>
 {problem&&<p className="inv-error" role="alert">{problem}</p>}
 {result&&<article className={'inv-answer tone-'+result.decision} aria-label={t('answer')}><span className="inv-kicker">{result.source==='local_demo'?t('localSource'):result.source==='reviewed_faq'?t('reviewedFAQ'):t('reference')}</span><h3>{t(result.decision)}</h3><p>{result.reply}</p>{result.checked_at&&<small>{t('checked')}{kgTime(result.checked_at,locale)}</small>}{resultPreference==='standard'&&result.decision!=='information'&&<p className="inv-package-policy">{recoveryText(locale,verifiedPolicy(details??result,true))}</p>}
 {details&&result.source==='local_demo'&&(result.decision==='available'||result.decision==='unavailable')&&<><div className="inv-guest-rooms">{(Array.isArray(details.categories)?details.categories:[]).filter(c=>c.available_units>0&&Object.hasOwn(roomTypes,c.code)).map(c=><div key={c.code}><strong>{roomTypes[c.code]}</strong><small>{localizedCount(locale,c.available_units,'free')}</small><QuoteTile quote={details.quotes?.find(q=>q.category===c.code)} locale={locale} adultsOnly={resultAdults} source={details.price_scope==='local_demo'?result.source:'none'} duration={nights(visibleStay)}/></div>)}</div><small>{t('priceNote')}</small>
 <Alternatives priceScope={details.price_scope} alternatives={details.alternatives} stay={visibleStay} locale={locale} source={result.source} adultsOnly={resultAdults} nearby={resultNearby} choose={choose}/></>}
 {result.decision==='clarify'&&<small>{t('clarification')}</small>}
 {typeof result.context_token==='string'&&result.context_token.length>0&&<button type="button" className="inv-secondary inv-follow" onClick={continueQuestion}>{continuation[locale]}</button>}
 {(result.decision==='unknown'||result.decision==='handoff'||result.decision==='clarify')&&<div className="inv-handoff"><p>{t('contactScope')}</p><a href="#wc-guide">{t('contacts')}</a>{onHandoff&&<><p>{transferScope[locale]}</p><button type="button" className="inv-secondary" disabled={transferring} onClick={()=>void handoff()}>{transfer[locale]}</button></>}{transferStatus&&<p role="status">{transferStatus}</p>}</div>}</article>}
 </div>}</details>
}

