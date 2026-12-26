import {useRef,useState,useEffect} from 'react'
import {useLocale,formatNumber} from '../i18n/locale'
import {api} from '../api'
import {QuoteTile,roomTypes,validAlternatives} from './Results'
import {safePreview,nights} from './rules'
import type {Preview,Alternative} from './rules'
import {checkedCapacity,immediateAlternatives,matchingPreview,readOnlyQuery,recoveryText,regularRates,verifiedPolicy} from './quoteRecovery'
import type {HotelFacts,QuoteResponse,RatePreference,DraftPreference} from './quoteRecovery'

type Props={reply:QuoteResponse;facts:HotelFacts|null;demo:boolean;org:string;busy?:boolean;preference:RatePreference;onPreference:(p:RatePreference)=>void;onAsk?:(f:HotelFacts,p:DraftPreference)=>void;onChoose?:(a:Alternative,p:RatePreference)=>void;onRate?:(rateId:string)=>void}
/** A quote refusal never changes dates or assigns a booking. It is a neutral explanation plus explicitly selected next steps. */
export function QuoteGuidance({reply,facts,demo,org,busy=false,preference,onPreference,onAsk,onChoose,onRate}:Props){
 const locale=useLocale(),t=(k:Parameters<typeof recoveryText>[1])=>recoveryText(locale,k)
 const [preview,setPreview]=useState<Preview|null>(null),[loading,setLoading]=useState(false),[failure,setFailure]=useState('')
 const generation=useRef(0)
 useEffect(()=>()=>{generation.current++},[reply])
 const policy=verifiedPolicy(preview?.details??reply,demo)
 const capacity=checkedCapacity(reply,demo,facts)
 const headline=reply.offer?'package':reply.reason==='capacity_mismatch'?'capacity':reply.reason==='package_dates'||reply.reason==='mandatory_package'||reply.reason==='standard_rate_unavailable'?'package':reply.reason==='sales_closed'?'sales':'noOffer'
 const supported=demo&&facts&&readOnlyQuery(facts,preference)
 const stay=facts?{arrival:facts.check_in,departure:facts.check_out,guests:String(facts.adults)}:null
 async function check(){
  if(!supported||!facts||loading)return
  const turn=++generation.current;setLoading(true);setFailure('');setPreview(null)
  try{const value=await api<Preview>('/api/'+encodeURIComponent(org)+'/part1/availability/ask',{profile:'hotel',language:locale,query:supported})
      if(!safePreview(value)||!matchingPreview(value,facts))throw Error('unverified data')
      if(generation.current===turn)setPreview(value)
  }catch{if(generation.current===turn)setFailure(t('noRead'))}finally{if(generation.current===turn)setLoading(false)}
 }
 const alternatives=preview&&stay?validAlternatives(preview.details?.alternatives,stay,preview.source,false).filter(a=>a.kind==='category'):immediateAlternatives(reply,facts,demo)
 const rates=preview&&facts&&preference==='standard'?regularRates(preview,facts,demo):[]
 return <section className="quote-guidance" aria-label={t(headline)}>
  <div className="quote-guidance-notice" role="status" aria-live="polite"><strong>{t(headline)}</strong>
  {reply.reason==='capacity_mismatch'&&<p>{capacity!==null?t('capacityVerified')+' '+capacity+'.':t('capacityUnknown')}</p>}
  {facts&&<p className="quote-guidance-facts"><b>{facts.category}</b> · {facts.check_in} → {facts.check_out} · {facts.adults} {locale==='en'?'adults':locale==='ky'?'чоң киши':'взрослых'}</p>}
  {facts&&<><p>{t(policy)}</p><p>{t('retain')}</p></>}</div>
  {(facts||preference==='standard')&&<><label className="quote-guidance-pref"><input type="checkbox" checked={preference==='standard'} disabled={busy||loading} onChange={e=>{generation.current++;onPreference(e.target.checked?'standard':'any');setPreview(null);setFailure('');setLoading(false)}}/>{t('preference')}</label>{reply.rate_preference==='standard'&&<small>{t('storedPreference')}</small>}</>}
  {facts&&<><div className="quote-guidance-actions">{supported&&<button type="button" disabled={busy||loading} onClick={()=>void check()}>{loading?t('asking'):t('check')}</button>}
  {onAsk&&<button type="button" disabled={busy} onClick={()=>onAsk(facts,reply.rate_preference==='standard'&&preference==='any'?'reset':preference)}>{t('ask')}</button>}</div>
  {onAsk&&<small>{t('draftHint')}</small>}</>}
  {!supported&&!onAsk&&<p>{t('unavailableLocal')}</p>}
  {failure&&<p role="status">{failure}</p>}
  {preview&&<div className="quote-guidance-results"><p role="status">{preview.reply}</p>
    {rates.map(r=><button key={r.rate_id} type="button" disabled={busy||!onRate} onClick={()=>{if(onRate&&facts&&regularRates(preview,facts,demo).some(x=>x.rate_id===r.rate_id))onRate(r.rate_id)}}>{t('sendRate')} · {formatNumber(Number(r.total),{maximumFractionDigits:2},locale)} KGS</button>)}
    {preference==='standard'&&!rates.length&&<p>{t('noRegular')}</p>}
    </div>}
  {alternatives.length>0&&<div className="quote-guidance-results"><h4>{t('alternative')}</h4><small>{t('alternativeHelp')}</small><ul>{alternatives.map(a=><li key={a.category}><b>{roomTypes[a.category]}</b><span>{a.arrival} → {a.departure}</span>{stay&&a.quote&&<QuoteTile quote={a.quote} locale={locale} adultsOnly={true} source={preview?.details?.price_scope==='local_demo'?'local_demo':'none'} duration={nights(stay)}/>}
    {(onChoose||onAsk)&&<button type="button" disabled={busy} onClick={()=>{if(onChoose)onChoose(a,reply.rate_preference==='standard'?'standard':preference);else if(onAsk&&facts)onAsk({...facts,category:roomTypes[a.category]},reply.rate_preference==='standard'?'standard':preference)}}>{t('selectAlternative')} · {roomTypes[a.category]}</button>}</li>)}</ul></div>}
 </section>
}

