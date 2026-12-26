import {nights,shiftDate} from './rules'

export type RoomCounts={gross:number;supply:number;out_of_service:number;free:number;held:number;confirmed:number}
type Ratios={confirmed_ratio:number|null;blocked_ratio:number|null}
type Day=Ratios&{date:string;counts:RoomCounts}
type Category=Ratios&{code:string;counts:RoomCounts}
export type RoomNights=Ratios&{source:'local_demo'|'none';status:'known'|'unknown';reason:string;arrival:string;departure:string;nights:number;checked_at:string|null;horizon:{start:string;end:string}|null;counts:RoomCounts|null;actual_occupancy_rate:null;revenue:null;days:Day[];categories:Category[]}
export type Period={arrival:string;departure:string}
const fields:readonly (keyof RoomCounts)[]=['gross','supply','out_of_service','free','held','confirmed']
export const categoryLabels:Record<string,string>={standard_twin:'Standard Twin',standard_double:'Standard Double',comfort:'Comfort',family:'Family'}
export function periodNights(p:Period){return nights({...p,guests:'1'})}
export function validPeriod(p:Period){const n=periodNights(p);return Number.isInteger(n)&&n>=1&&n<=30}
function counts(v:unknown):v is RoomCounts{
 if(!v||typeof v!=='object')return false
 const r=v as RoomCounts
 return fields.every(k=>Number.isSafeInteger(r[k])&&r[k]>=0)&&r.gross===r.supply+r.out_of_service&&r.supply===r.free+r.held+r.confirmed
}
function validRatio(v:unknown):v is number{return typeof v==='number'&&Number.isFinite(v)&&v>=0&&v<=1}
function ratios(row:Ratios,c:RoomCounts){return c.supply?validRatio(row.confirmed_ratio)&&validRatio(row.blocked_ratio)&&Math.abs(row.confirmed_ratio-c.confirmed/c.supply)<1e-9&&Math.abs(row.blocked_ratio-(c.confirmed+c.held)/c.supply)<1e-9:row.confirmed_ratio===null&&row.blocked_ratio===null}
export function safeRoomNights(v:unknown,p:Period):v is RoomNights {
 if(!v||typeof v!=='object'||!validPeriod(p))return false
 const r=v as RoomNights
 if(r.arrival!==p.arrival||r.departure!==p.departure||r.nights!==periodNights(p)||r.actual_occupancy_rate!==null||r.revenue!==null||!Array.isArray(r.days)||!Array.isArray(r.categories))return false
 if(r.status==='unknown')return ['local_demo','none'].includes(r.source)&&r.counts===null&&r.confirmed_ratio===null&&r.blocked_ratio===null&&!r.days.length&&!r.categories.length
 if(r.status!=='known'||r.source!=='local_demo'||!r.checked_at||!Number.isFinite(Date.parse(r.checked_at))||!counts(r.counts)||!ratios(r,r.counts)||r.days.length!==r.nights||r.categories.length!==4)return false
 if(!r.horizon||typeof r.horizon.start!=='string'||typeof r.horizon.end!=='string'||shiftDate(r.horizon.start,0)!==r.horizon.start||shiftDate(r.horizon.end,0)!==r.horizon.end||r.horizon.start>p.arrival||r.horizon.end<p.departure)return false
 if(!r.days.every((d,i)=>d?.date===shiftDate(p.arrival,i)&&counts(d.counts)&&ratios(d,d.counts)))return false
 if(!r.categories.every(c=>c&&Object.hasOwn(categoryLabels,c.code)&&counts(c.counts)&&ratios(c,c.counts))||new Set(r.categories.map(c=>c.code)).size!==4)return false
 const totals=r.counts
 return fields.every(k=>r.days.reduce((sum,d)=>sum+d.counts[k],0)===totals[k]&&r.categories.reduce((sum,c)=>sum+c.counts[k],0)===totals[k])
}
