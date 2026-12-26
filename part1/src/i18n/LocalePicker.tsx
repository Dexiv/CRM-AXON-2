import {setLocale,supportedLocales,useLocale} from './locale'
import type {Locale} from './locale'
const labels={ru:'Язык интерфейса',ky:'Интерфейстин тили',en:'Interface language'}
export function LocalePicker({disabled=false}:{disabled?:boolean}){const locale=useLocale();return <label className="ax-locale"><span>{labels[locale]}</span><select aria-label={labels[locale]} value={locale} disabled={disabled} onChange={e=>setLocale(e.target.value as Locale)}>{Object.entries(supportedLocales).map(([key,label])=><option key={key} value={key} lang={key}>{label}</option>)}</select></label>}

