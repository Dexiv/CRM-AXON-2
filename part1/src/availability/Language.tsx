import {locales,tr} from './locale'
import type {Locale} from './locale'
export function AvailabilityLanguage({locale,onChange,disabled=false,global=false}:{locale:Locale;onChange:(l:Locale)=>void;disabled?:boolean;global?:boolean}){
 const label=global?({ru:'Язык интерфейса',ky:'Интерфейс тили',en:'Interface language'}[locale]):tr(locale,'language')
 return <label className="inv-language"><span>{label}</span><select aria-label={label} value={locale} disabled={disabled} onChange={e=>{const l=e.target.value;if(l==='ru'||l==='ky'||l==='en')onChange(l)}}>{Object.entries(locales).map(([key,label])=><option key={key} value={key} lang={key}>{label}</option>)}</select></label>
}

