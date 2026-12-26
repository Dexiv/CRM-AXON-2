import {formats,localizedCount,tr} from './locale'
import type {Locale,TextKey} from './locale'
/** The UI deals in calendar dates, never local-midnight timestamp arithmetic. */
export type Stay = {arrival:string; departure:string; guests:string}
export type Category = {code:string; label:string; capacity:number; available_units:number}
export type HoldState = 'held'|'confirmed'|'expired'|'cancelled'
export type Hold = {id:string;unit:string;category:string;arrival:string;departure:string;guests:number;state:HoldState;expires_at:string|null}
export type Rate={rate_kind?:'standard'|'package';rate_id:string;total:string;currency:'KGS';basis:'nightly'|'package';nightly_amount:string|null;night_count:number;campaign:string|null}
export type PolicyEvidence={package_policy?:'mandatory'|'optional'|'unknown';package_source?:'local_demo'|'none';package_reason?:string}
export type Quote=PolicyEvidence&{category:string;status:'priced'|'unknown'|'unavailable';reason:string;source:'local_demo'|'none';currency:'KGS'|null;nights:number;options:Rate[];profile_version:number|null;checked_at:string;valid_until:string|null}
export type Alternative={kind:'category'|'dates';category:string;label:string;arrival:string;departure:string;guests:number;available_units:number;source:'local_demo'|'pms_snapshot';checked_at:string;quote?:Quote}
export type Detail=PolicyEvidence&{rate_preference?:'any'|'standard';arrival:string;departure:string;guests:number;category:string|null;categories:Category[];data_as_of?:string|null;quotes?:Quote[];alternatives?:Alternative[];price_scope?:'local_demo'|'none';adults_only?:boolean;nearby?:boolean}
export type Snapshot = PolicyEvidence&{source:'local_demo'|'pms_snapshot'|'none';data_as_of?:string|null;status:'available'|'unavailable'|'unknown';reason:string;checked_at:string;arrival:string;departure:string;guests:number;categories:Category[];horizon:{start:string;end:string}|null;can_manage:boolean;holds_truncated?:boolean;holds:Hold[];quotes?:Quote[];alternatives?:Alternative[];price_scope?:'local_demo'|'none'}
export type Preview = PolicyEvidence&{decision:'available'|'unavailable'|'clarify'|'unknown'|'handoff'|'information';reply:string;missing:string[];source:'local_demo'|'pms_snapshot'|'none'|'reviewed_faq';checked_at:string|null;details?:Detail|null;context_token?:string|null}
const DAY=86400000
function day(s:string){if(!/^\d{4}-\d{2}-\d{2}$/.test(s))return NaN;const ms=Date.parse(s+'T00:00:00Z');return Number.isFinite(ms)&&new Date(ms).toISOString().slice(0,10)===s?ms:NaN}
export function hotelToday(now=new Date()){
  const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Bishkek',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(now)
  return ['year','month','day'].map(k=>parts.find(p=>p.type===k)?.value).join('-')
}
export function shiftDate(s:string,n:number){const ms=day(s);return Number.isFinite(ms)?new Date(ms+n*DAY).toISOString().slice(0,10):''}
export function nights(s:Stay){return (day(s.departure)-day(s.arrival))/DAY}
export function initialStay(today=hotelToday()):Stay{return {arrival:shiftDate(today,1),departure:shiftDate(today,3),guests:'2'}}
export function stayIssue(s:Stay,today=hotelToday(),locale:Locale='ru'):{field:keyof Stay;message:string}|null{
 if(!Number.isFinite(day(s.arrival)))return {field:'arrival',message:tr(locale,'invalidArrival')}
 if(s.arrival<today)return {field:'arrival',message:tr(locale,'pastArrival')}
 if(!Number.isFinite(day(s.departure))||nights(s)<=0)return {field:'departure',message:tr(locale,'invalidDeparture')}
 if(nights(s)>30)return {field:'departure',message:tr(locale,'maxNights')}
 if(!/^[1-8]$/.test(s.guests))return {field:'guests',message:tr(locale,'invalidGuests')}
 return null
}
export function lookupParams(s:Stay,opts?:{adultsOnly:boolean;nearby:boolean}){return new URLSearchParams({arrival:s.arrival,departure:s.departure,guests:s.guests,...(opts?{options:'1',...(opts.adultsOnly?{adults_only:'1'}:{}),...(opts.nearby?{nearby:'1'}:{})}:{})}).toString()}
export function guestQuestion(s:Stay,category:string){return 'Проверь наличие номеров с '+s.arrival+' по '+s.departure+' для '+s.guests+' гостей'+(category?'. Категория: '+category:'')+'.'}
export function plural(n:number,one:string,few:string,many:string){const a=Math.abs(n)%100,b=a%10;return a>=11&&a<=14?many:b===1?one:b>=2&&b<=4?few:many}
export function nightLabel(n:number){return n+' '+plural(n,'ночь','ночи','ночей')}
export function dateLabel(s:string,locale:Locale='ru'){const t=day(s);return Number.isFinite(t)?new Intl.DateTimeFormat(formats[locale],{day:'numeric',month:'short',timeZone:'UTC'}).format(t):'—'}
export function kgTime(s:string|null,locale:Locale='ru'){if(!s||!Number.isFinite(Date.parse(s)))return '—';return new Intl.DateTimeFormat(formats[locale],{year:'numeric',day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Bishkek'}).format(new Date(s))+' (UTC+6)'}
export const holdLabels:Record<HoldState,string>={held:'Удерживается',confirmed:'Закреплён на стенде',expired:'Время истекло',cancelled:'Освобождён'}
export function categoryState(c:Category,n:number){return n>c.capacity?'capacity':c.available_units>0?'free':'busy'}
export function sourceReason(s:Snapshot,locale:Locale='ru'){
 if(locale!=='ru'){if(s.reason==='outside_horizon'&&s.horizon)return tr(locale,'horizon')+' '+dateLabel(s.horizon.start,locale)+' → '+dateLabel(s.horizon.end,locale);if(s.reason==='source_stale')return tr(locale,'stale');if(s.reason==='source_invalid'||s.reason==='source_unavailable')return tr(locale,'invalidSource');if(s.source==='none'||s.reason==='no_source')return tr(locale,'unconfigured');return tr(locale,'unverifiedSource')}
 if(s.reason==='outside_horizon'&&s.horizon)return 'Источник покрывает заезды с '+dateLabel(s.horizon.start)+' и выезды до '+dateLabel(s.horizon.end)+'. Выберите даты в этом диапазоне.'
 if(s.reason==='source_stale')return 'Снимок поставщика устарел. Проверьте свежий экспорт или свяжитесь с ответственным.'
 if(s.reason==='source_invalid'||s.reason==='source_unavailable')return 'Источник временно недоступен или вернул некорректные данные. Не делайте выводов о свободных номерах.'
 if(s.source==='none'||s.reason==='no_source')return 'Для этой организации нет подключённого источника. Уточните наличие у ответственного сотрудника.'
 return 'Источник не может подтвердить наличие для выбранного периода. Не обещайте гостю номер без сверки.'
}
export function issueText(code:string,locale:Locale='ru'){
 if(locale!=='ru'){const keys=['inventory_busy','inventory_unavailable','inventory_unknown','inventory_idempotency_conflict','inventory_hold_expired','inventory_hold_closed','forbidden','denied','invalid_input'];return tr(locale,keys.includes(code)?code as TextKey:'error')}const known:Record<string,string>={inventory_busy:'Фонд обновляется другим сотрудником. Проверьте остаток и повторите действие.',inventory_unavailable:'Кто-то уже занял последний подходящий номер. Проверьте остаток ещё раз.',inventory_unknown:'Источник не может подтвердить остаток. Действие не выполнено.',inventory_idempotency_conflict:'Удержание с этим номером запроса имеет другие параметры. Сначала обновите список.',inventory_hold_expired:'Срок удержания истёк. Проверьте остаток и при необходимости создайте новое.',inventory_hold_closed:'Состояние удержания уже изменилось. Обновите список.',forbidden:'У вашей роли нет доступа к этой операции.',denied:'Нет доступа. Войдите в CRM заново.',invalid_input:'Проверьте период, категорию и число гостей.'};return known[code]??'Сервер не подтвердил действие. Проверьте соединение и обновите данные.'}
export function safeSnapshot(s:Snapshot):boolean{
 if(!s||!['local_demo','pms_snapshot','none'].includes(s.source)||!['available','unavailable','unknown'].includes(s.status)||!Array.isArray(s.categories)||!Array.isArray(s.holds))return false
 if(!s.categories.every(c=>c&&typeof c.code==='string'&&typeof c.label==='string'&&Number.isInteger(c.capacity)&&c.capacity>0&&Number.isInteger(c.available_units)&&c.available_units>=0))return false
 if(s.status==='unknown')return true
 if(s.source==='none'||!Number.isFinite(Date.parse(s.checked_at))||(s.source==='pms_snapshot'&&!Number.isFinite(Date.parse(s.data_as_of??''))))return false
 return (s.status==='available')===s.categories.some(c=>c.capacity>=s.guests&&c.available_units>0)
}
export function safePreview(v:Preview):boolean{return !!v&&['local_demo','pms_snapshot','none','reviewed_faq'].includes(v.source)&&['available','unavailable','clarify','unknown','handoff','information'].includes(v.decision)&&typeof v.reply==='string'&&!!v.reply.trim()&&(v.decision!=='information'||v.source==='reviewed_faq')&&(!['available','unavailable'].includes(v.decision)||(v.source==='local_demo'||v.source==='pms_snapshot'))}

