import {hotelToday,nights,shiftDate} from './rules'
import type {Stay} from './rules'
import {tr,localizedCount} from './locale'
import type {Locale} from './locale'
export function StayFields({id,stay,onChange,issue,disabled,locale='ru'}:{locale?:Locale;id:string;stay:Stay;onChange:(s:Stay)=>void;issue?:{field:keyof Stay;message:string}|null;disabled?:boolean}){
 const count=nights(stay),today=hotelToday()
 function attributes(k:keyof Stay){return {id:id+'-'+k,disabled,required:true,'aria-invalid':issue?.field===k||undefined,'aria-describedby':issue?.field===k?id+'-issue':undefined,value:stay[k],onChange:(e:React.ChangeEvent<HTMLInputElement>)=>onChange({...stay,[k]:e.target.value})}}
 return <div className="inv-fields"><label htmlFor={id+'-arrival'}>{tr(locale,'arrival')}<input type="date" min={today} {...attributes('arrival')}/></label>
 <label htmlFor={id+'-departure'}>{tr(locale,'departure')}<input type="date" min={shiftDate(stay.arrival,1)||today} max={shiftDate(stay.arrival,30)||undefined} {...attributes('departure')}/></label>
 <label htmlFor={id+'-guests'}>{tr(locale,'guests')}<input type="number" min={1} max={8} step={1} inputMode="numeric" {...attributes('guests')}/></label>
 <div className="inv-period"><span>{tr(locale,'duration')}</span><strong>{Number.isFinite(count)&&count>0?localizedCount(locale,count,'night'):'—'}</strong></div>
 {issue&&<p className="inv-error" id={id+'-issue'} role="alert">{issue.message}</p>}</div>
}

