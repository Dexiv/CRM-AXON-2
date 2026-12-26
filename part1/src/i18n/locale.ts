import {useSyncExternalStore} from 'react'
import core from './core'
import editor from './editor'
import channels from './channels'
import workflows from './workflows'
export type Locale='ru'|'ky'|'en'
export type Dictionary=Record<string,readonly [string,string]>
const dictionary:Dictionary=Object.assign(Object.create(null),core,editor,channels,workflows)
export const supportedLocales:Record<Locale,string>={ru:'Русский',ky:'Кыргызча',en:'English'}
const formatting:Record<Locale,string>={ru:'ru-RU',ky:'ky-KG',en:'en-GB'}
const KEY='axon.locale.v1'
function valid(v:unknown):v is Locale{return v==='ru'||v==='ky'||v==='en'}
function stored():Locale{try{const v=globalThis.localStorage.getItem(KEY);return valid(v)?v:'ru'}catch{return 'ru'}}
let selected=stored()
const listeners=new Set<()=>void>()
function syncDocument(){if(typeof document!=='undefined')document.documentElement.lang=selected}
syncDocument()
function publish(l:Locale){if(l===selected)return;selected=l;syncDocument();listeners.forEach(fn=>fn())}
export const getLocale=()=>selected
export function setLocale(l:Locale){if(!valid(l))return;try{globalThis.localStorage.setItem(KEY,l)}catch{}publish(l)}
if(typeof window!=='undefined'){window.addEventListener('storage',e=>{if(e.key===KEY&&valid(e.newValue))publish(e.newValue)})}
const subscribe=(cb:()=>void)=>{listeners.add(cb);return()=>{listeners.delete(cb)}}
export function useLocale(){return useSyncExternalStore(subscribe,getLocale,()=> 'ru' as Locale)}
export function formatLocale(locale:Locale=selected){return formatting[locale]}
const normalize=(s:string)=>s.trim().replace(/\s+/g,' ')
/** Exact static UI keys only. Unknown/user-authored text is not interpreted or sent anywhere. */
export function t(ru:string,locale:Locale=selected):string{
 if(locale==='ru'||typeof ru!=='string')return ru
 const key=normalize(ru),row=dictionary[key]
 if(!row)return ru
 // Concatenated UI fragments may intentionally contain leading/trailing spaces.
 return (ru.match(/^\s*/)?.[0]||'')+row[locale==='ky'?0:1]+(ru.match(/\s*$/)?.[0]||'')
}
export function useTranslation(){const locale=useLocale();return {locale,t:(key:string)=>t(key,locale)}}
export function formatDateTime(value:string|Date,opts?:Intl.DateTimeFormatOptions,locale:Locale=selected){const date=value instanceof Date?value:new Date(value);if(Number.isNaN(date.valueOf()))return typeof value==='string'?value:'—';return new Intl.DateTimeFormat(formatLocale(locale),opts).format(date)}
export function formatNumber(value:number,opts?:Intl.NumberFormatOptions,locale:Locale=selected){return new Intl.NumberFormat(formatLocale(locale),opts).format(value)}
export function hasTranslation(key:string){return Object.hasOwn(dictionary,normalize(key))}

