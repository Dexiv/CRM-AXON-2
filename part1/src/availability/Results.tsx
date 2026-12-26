import {useEffect,useState} from 'react'
import {dateLabel,kgTime,nights} from './rules'
import type {Alternative,Quote,Rate,Stay} from './rules'
import {formats,localizedCount,tr} from './locale'
import type {Locale} from './locale'

export const roomTypes:Record<string,string>={standard_twin:'Standard Twin',standard_double:'Standard Double',comfort:'Comfort',family:'Family'}
const amount=(s:unknown)=>typeof s==='string'&&/^\d{1,11}(\.\d{1,2})?$/.test(s)&&Number.isFinite(Number(s))&&Number(s)>0
function money(s:string,l:Locale){return new Intl.NumberFormat(formats[l],{maximumFractionDigits:2}).format(Number(s))+' KGS'}
function rateValid(row:Rate,n:number){
 return !!row&&typeof row.rate_id==='string'&&row.currency==='KGS'&&row.night_count===n&&amount(row.total)&&
 (row.basis==='nightly'?amount(row.nightly_amount)&&Math.round(Number(row.total)*100)===Math.round(Number(row.nightly_amount)*100)*n:row.basis==='package'&&row.nightly_amount===null)
}
export function quoteRates(q:Quote|undefined,adultsOnly:boolean,source:string,expectedNights?:number,now=Date.now()):Rate[]{
 if(!q||!adultsOnly||source!=='local_demo'||q.source!=='local_demo'||q.status!=='priced'||q.currency!=='KGS'||!q.valid_until||!(Date.parse(q.valid_until)>now)||!Number.isInteger(q.nights)||q.nights<1||q.nights>30||(expectedNights!==undefined&&q.nights!==expectedNights)||!Array.isArray(q.options)||!q.options.length||q.options.length>30||!q.options.every(r=>rateValid(r,q.nights)))return []
 return q.options
}
/** Alternate periods/categories are still a read; no allocation or quote acceptance. */
export function validAlternatives(rows:unknown,stay:Stay,source:string,nearby:boolean):Alternative[]{
 if(!Array.isArray(rows)||source==='none')return []
 const duration=nights(stay),seen=new Set<string>()
 return rows.filter((r):r is Alternative=>{
  if(!r||typeof r.category!=='string'||!Object.hasOwn(roomTypes,r.category)||r.source!==source||r.guests!==Number(stay.guests)||!Number.isInteger(r.available_units)||r.available_units<1||typeof r.checked_at!=='string'||!Number.isFinite(Date.parse(r.checked_at)))return false
  if(!/^\d{4}-\d{2}-\d{2}$/.test(r.arrival)||!/^\d{4}-\d{2}-\d{2}$/.test(r.departure)||nights({arrival:r.arrival,departure:r.departure,guests:String(r.guests)})!==duration)return false
  const shift=Math.round((Date.parse(r.arrival)-Date.parse(stay.arrival))/86400000)
  const ok=r.kind==='category'?shift===0:r.kind==='dates'&&nearby&&Math.abs(shift)>=1&&Math.abs(shift)<=3
  const key=r.category+':'+r.arrival+':'+r.departure
  if(!ok||seen.has(key))return false
  seen.add(key);return true
 }).slice(0,6)
}
export function PriceFlags({locale,adultsOnly,nearby,changeAdults,changeNearby,disabled=false}:{locale:Locale;adultsOnly:boolean;nearby:boolean;changeAdults:(v:boolean)=>void;changeNearby:(v:boolean)=>void;disabled?:boolean}){
 return <div className="inv-flags"><label><input type="checkbox" disabled={disabled} checked={adultsOnly} onChange={e=>changeAdults(e.target.checked)}/><span>{tr(locale,'allAdults')}<small>{tr(locale,'adultsHint')}</small></span></label><label><input type="checkbox" disabled={disabled} checked={nearby} onChange={e=>changeNearby(e.target.checked)}/><span>{tr(locale,'nearby')}</span></label></div>
}
export function QuoteTile({quote,locale,adultsOnly,source,duration}:{quote?:Quote;locale:Locale;adultsOnly:boolean;source:string;duration:number}){
 const [now,setNow]=useState(()=>Date.now())
 useEffect(()=>{const interval=window.setInterval(()=>setNow(Date.now()),15000);return()=>window.clearInterval(interval)},[])
 const rates=quoteRates(quote,adultsOnly,source,duration,now)
 if(!quote||!rates.length)return <div className="inv-quote inv-quote-unknown"><span>{quote?.status==='unavailable'?tr(locale,'quoteUnavailable'):quote?.status==='priced'?tr(locale,'freshQuote'):tr(locale,'noPrice')}</span></div>
 return <div className="inv-quote"><span className="inv-kicker">{tr(locale,'quotes')}</span>{rates.map((r,i)=><div className="inv-rate" key={r.rate_id+':'+i}>
 {rates.length>1&&<small>{tr(locale,'rate')} {i+1}</small>}
 <span>{tr(locale,'total')}</span><strong>{money(r.total,locale)}</strong><small>{r.basis==='nightly'&&r.nightly_amount!==null?money(r.nightly_amount,locale)+' / '+tr(locale,'perNight'):tr(locale,'package')} · {localizedCount(locale,r.night_count,'night')}</small>
 </div>)}<small>{tr(locale,'validUntil')}{kgTime(quote.valid_until,locale)}</small></div>
}
export function Alternatives({alternatives,stay,locale,adultsOnly,source,nearby,choose,priceScope}:{priceScope?:string;alternatives?:Alternative[];stay:Stay;locale:Locale;adultsOnly:boolean;source:string;nearby:boolean;choose:(a:Alternative)=>void}){
 const rows=validAlternatives(alternatives,stay,source,nearby)
 if(!rows.length)return null
 return <section className="inv-alternatives" aria-label={tr(locale,'alternatives')}><h3>{tr(locale,'alternatives')}</h3><p>{tr(locale,'altNote')}</p><ul>{rows.map(a=><li key={a.category+':'+a.arrival}>
 <div><span className="inv-kicker">{tr(locale,a.kind==='dates'?'alternativeDates':'alternativeType')}</span><strong>{roomTypes[a.category]}</strong><small>{dateLabel(a.arrival,locale)} → {dateLabel(a.departure,locale)} · {localizedCount(locale,a.available_units,'free')}</small>{a.quote&&<QuoteTile quote={a.quote} locale={locale} adultsOnly={adultsOnly} source={priceScope==='local_demo'?source:'none'} duration={nights(stay)}/>}</div>
 <button type="button" className="inv-secondary" onClick={()=>choose(a)}>{tr(locale,'recalculate')}</button></li>)}</ul></section>
}

