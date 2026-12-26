import type {Offer} from '../api'
import type {Locale} from '../i18n/locale'
import type {Rate,Quote,Preview,Alternative} from './rules'
import {quoteRates} from './Results'
import {nights} from './rules'

export type PackagePolicy='mandatory'|'optional'|'unknown'
export type RatePreference='any'|'standard'
export type DraftPreference=RatePreference|'reset'
export type QuoteMetadata={rate_preference?:RatePreference;package_policy?:PackagePolicy;package_source?:'local_demo'|'none';package_reason?:string;capacity_max?:number;requested_category?:string;guests?:number}
export type QuoteResponse=QuoteMetadata&{offer?:Offer;reason?:string;same_stay_alternatives?:{code:string;label:string;capacity:number;available_units:number;arrival:string;departure:string;guests:number;source:string;checked_at:string}[]}
export type HotelFacts={category:string;adults:number;rooms:number;children_ages:string;check_in:string;check_out:string}
export const categoryMap:Record<string,string>={Twin:'standard_twin',Double:'standard_double',Comfort:'comfort',Family:'family',standard_twin:'standard_twin',standard_double:'standard_double',comfort:'comfort',family:'family'}
export function scopedFacts(fields:Record<string,unknown>):HotelFacts|null{
 const {category,adults,rooms,children_ages,check_in,check_out}=fields
 if(typeof category!=='string'||!Number.isInteger(adults)||Number(adults)<1||Number(adults)>12||rooms!==1||typeof children_ages!=='string'||typeof check_in!=='string'||typeof check_out!=='string')return null
 return {category,adults:Number(adults),rooms:1,children_ages,check_in,check_out}
}
// A local room-only choice must never let a generic Calculate choose a package.
// Rate ids here are supplied only by the matching, verified regularRates path.
export function allowsQuote(preference:RatePreference,verifiedRateId?:string):boolean{
 return preference!=='standard'||!!verifiedRateId
}
export function allowsAccept(preference:RatePreference,offer:Offer|null|undefined,verifiedOfferId:string|null|undefined):boolean{
 return preference!=='standard'||!!offer&&offer.id===verifiedOfferId
}
export function verifiedPolicy(meta:QuoteMetadata|null|undefined,demo:boolean):PackagePolicy{
 return demo&&meta?.package_source==='local_demo'&&(meta.package_policy==='mandatory'||meta.package_policy==='optional')?meta.package_policy:'unknown'
}
export function checkedCapacity(meta:QuoteResponse,demo:boolean,facts:HotelFacts|null):number|null{
 return demo&&meta.reason==='capacity_mismatch'&&facts&&meta.requested_category===categoryMap[facts.category]&&meta.guests===facts.adults&&Number.isInteger(meta.capacity_max)&&Number(meta.capacity_max)>0&&facts.adults>Number(meta.capacity_max)?Number(meta.capacity_max):null
}
export function immediateAlternatives(reply:QuoteResponse,facts:HotelFacts|null,demo:boolean):Alternative[]{
 if(!demo||!facts||!Array.isArray(reply.same_stay_alternatives))return []
 const seen=new Set<string>(),out:Alternative[]=[]
 for(const row of reply.same_stay_alternatives){
  if(!row||row.source!=='local_demo'||!Object.values(categoryMap).includes(row.code)||row.code===categoryMap[facts.category]||seen.has(row.code)||row.arrival!==facts.check_in||row.departure!==facts.check_out||row.guests!==facts.adults||!Number.isInteger(row.capacity)||row.capacity<facts.adults||!Number.isInteger(row.available_units)||row.available_units<1||!Number.isFinite(Date.parse(row.checked_at)))continue
  seen.add(row.code);out.push({kind:'category',category:row.code,label:row.label,arrival:row.arrival,departure:row.departure,guests:row.guests,available_units:row.available_units,source:'local_demo',checked_at:row.checked_at})
 }
 return out.slice(0,4)
}
export function readOnlyQuery(f:HotelFacts,preference:RatePreference){
 if(!Object.hasOwn(categoryMap,f.category)||f.adults>8||!(f.children_ages==='none'||!f.children_ages.trim()))return null
 const duration=nights({arrival:f.check_in,departure:f.check_out,guests:String(f.adults)})
 if(!Number.isInteger(duration)||duration<1||duration>30)return null
 return {arrival:f.check_in,departure:f.check_out,guests:f.adults,category:categoryMap[f.category],adults_only:true,nearby:false,rate_preference:preference}
}
export function matchingPreview(p:Preview,f:HotelFacts):boolean{
 const d=p?.details
 return p.source==='local_demo'&&!!d&&d.arrival===f.check_in&&d.departure===f.check_out&&d.guests===f.adults&&d.category===categoryMap[f.category]&&d.adults_only===true
}
export function regularRates(p:Preview,f:HotelFacts,demo:boolean,now=Date.now()):Rate[]{
 if(!demo||!matchingPreview(p,f)||p.decision!=='available'||verifiedPolicy(p.details,demo)!=='optional'||p.details?.price_scope!=='local_demo')return []
 const quote=p.details.quotes?.find(q=>q.category===categoryMap[f.category]) as Quote|undefined
 return quoteRates(quote,true,'local_demo',nights({arrival:f.check_in,departure:f.check_out,guests:String(f.adults)}),now).filter(r=>r.rate_kind==='standard')
}
export function quoteDraft(f:HotelFacts,locale:Locale,preference:DraftPreference){
 const noPackage=preference==='standard',reset=preference==='reset'
 const children=f.children_ages==='none'||!f.children_ages.trim()
 // No personal contacts. These are the exact unsubmitted form values.
 if(locale==='en')return 'Can you check '+f.category+' for '+f.adults+' adults'+(children?' without children':', children ages '+f.children_ages)+', from '+f.check_in+' to '+f.check_out+'? '+(noPackage?'I prefer room only, without a package. ':reset?'Any rate is fine, a package is also acceptable. ':'Is the package required or optional? ')+'Please keep these dates and suggest a suitable room if needed.'
 if(locale==='ky')return f.check_in+' күнүнөн '+f.check_out+' күнүнө чейин '+f.category+' бөлмөсүн '+f.adults+' чоң кишиге'+(children?', балдарсыз':', балдардын жашы '+f.children_ages)+' текшерип бересизби? '+(noPackage?'Пакетсиз, бөлмө гана керек. ':reset?'Каалаган тариф, пакет да ылайыктуу. ':'Пакет милдеттүүбү же тандоогобу? ')+'Күндөрдү өзгөртпөй, керек болсо ылайыктуу бөлмө сунуштаңыз.'
 return 'Проверьте '+f.category+' на '+f.adults+' взрослых'+(children?', без детей':', дети '+f.children_ages)+', с '+f.check_in+' по '+f.check_out+'. '+(noPackage?'Хочу только проживание, без пакета. ':reset?'Можно любой тариф, пакет тоже подойдет. ':'Пакет обязателен или можно без него? ')+'Даты менять не хочу; предложите подходящий номер, если нужно.'
}
const copy={
 capacity:['Номер не подходит для указанного числа гостей','Бөлмө көрсөтүлгөн коноктордун санына ылайык эмес','Room does not accommodate the specified party'],
 capacityUnknown:['В выбранном варианте нельзя подтвердить размещение всей группы. Даты и число гостей сохранены.','Тандалган вариантка бүт топту жайгаштырууну ырастоо мүмкүн эмес. Күндөр жана коноктордун саны сакталды.','The chosen room cannot be confirmed for the whole party. Your dates and party size are saved.'],
 capacityVerified:['В проверенном учебном фонде вместимость одного номера —','Текшерилген окуу фондунда бир бөлмөнүн сыйымдуулугу —','The verified demo room capacity is'],
 package:['Условия пакета требуют проверки','Пакеттин шарттарын текшерүү керек','Package conditions need checking'],
 noOffer:['Предложение не найдено','Азырынча эсеп табылган жок','No quote available yet'],
 sales:['Продажа этого варианта не подтверждена','Бул варианттын сатылышы ырасталган жок','This rate is not confirmed for sale'],
 unknown:['Условия пакета на эти даты не подтверждены. Это не означает, что пакет обязателен или что номеров нет.','Бул күндөргө пакеттин шарттары ырасталган эмес. Бул пакет милдеттүү же бөлмөлөр жок дегенди билдирбейт.','Package terms are not verified for these dates. This does not mean a package is mandatory or rooms are full.'],
 mandatory:['В учебном каталоге для этого периода действует обязательный пакет. Без него расчёт не выдаётся. Это не подтверждение условий реального отеля.','Окуу каталогунда бул мөөнөткө милдеттүү пакет бар. Пакетсиз эсеп берилбейт. Бул чыныгы мейманкананын шарттарын ырастабайт.','The demo catalogue requires a package for this period. It cannot quote room-only here. This is not proof of the hotel’s real policy.'],
 optional:['В учебном каталоге пакет необязателен для подходящих обычных тарифов. Проверьте данные и доступный тариф без пакета.','Окуу каталогунда ылайыктуу кадимки тариф үчүн пакет милдеттүү эмес. Маалымат жана пакетсиз тарифти текшериңиз.','The demo catalogue permits eligible standard rates without a package. Check the details and available regular rate.'],
 retain:['Даты, категория и состав гостей сохранены. Можно оставить их без изменения и уточнить условия.','Күндөр, бөлмө түрү жана коноктордун курамы сакталды. Аларды өзгөртпөй шарттарды тактасаңыз болот.','Your dates, room category and party are saved. You can keep them and clarify the terms.'],
 guardedCalculate:['Вы выбрали проживание без пакета. Проверьте и выберите подтверждённый обычный тариф или снимите этот выбор.','Пакетсиз жашоону тандадыңыз. Ырасталган кадимки тарифти текшерип тандаңыз же бул тандоону алып салыңыз.','You selected room-only. Check and select a verified standard rate, or clear this preference.'],
 guardedAccept:['Это предложение не подтверждено как проживание без пакета. Выберите подтверждённый обычный тариф или снимите этот выбор.','Бул сунуш пакетсиз жашоо катары ырасталган эмес. Ырасталган кадимки тарифти тандаңыз же бул тандоону алып салыңыз.','This offer is not confirmed as room-only. Select a verified standard rate or clear this preference.'],
 storedPreference:['В текущем диалоге сохранено «без пакета». Изменить предпочтение можно явным сообщением в чат.','Учурдагы чатта «пакетсиз» тандоо сакталган. Аны чатта ачык билдирүү менен өзгөртсөңүз болот.','Room-only preference is saved in this conversation. Change it with an explicit chat message.'],
 selectAlternative:['Проверить вариант','Вариантты текшерүү','Check option'],
 preference:['Только проживание, без пакета','Пакетсиз, бөлмө гана','Room only, without a package'],
 check:['Проверить варианты на эти даты','Ушул күндөргө варианттарды текшерүү','Check options for these dates'],
 ask:['Задать вопрос в чате','Чатта суроо берүү','Ask in chat'],
 asking:['Проверяем учебный источник…','Окуу булагын текшерүүдө…','Checking demo source…'],
 noRead:['Не удалось проверить варианты. Наличие и стоимость не подтверждены.','Варианттарды текшере алган жокпуз. Бош орун жана баа ырасталган жок.','Could not verify options. Availability and price are unconfirmed.'],
 sendRate:['Запросить расчёт по этому тарифу','Бул тариф боюнча эсеп сураңыз','Request quote for this rate'],
 noRegular:['Подтверждённого обычного тарифа нет; это не доказательство отсутствия номеров.','Ырасталган кадимки тариф жок; бул бөлмө жок деген далил эмес.','No verified regular rate; this does not prove that no rooms are available.'],
 alternative:['Проверенные альтернативы на те же даты','Ушул күндөргө текшерилген башка варианттар','Verified alternatives for the same dates'],
 alternativeHelp:['Варианты из учебного фонда — не реальная бронь. Выбор изменит только категорию для нового расчёта или подготовит вопрос.','Окуу фондунун варианттары — чыныгы брондоо эмес. Тандоо жаңы эсеп үчүн бөлмө түрүн гана өзгөртөт же суроо даярдайт.','These are demo inventory options, not real reservations. Selecting one changes only the room category for a new quote or prepares a question.'],
 draftHint:['Вопрос будет подставлен без отправки. Его можно изменить.','Суроо жөнөтүлбөй киргизилет. Аны өзгөртсөңүз болот.','The question is inserted without sending. You can edit it.'],
 unavailableLocal:['Проверка вариантов доступна только для учебных данных Nomad Camp.','Варианттарды текшерүү Nomad Camp окуу маалыматтары үчүн гана жеткиликтүү.','Option checking is available only for the Nomad Camp demo data.'],
 localQuestion:['Задать вопрос локальному помощнику','Жергиликтүү жардамчыга суроо берүү','Ask the local assistant'],
 localHelp:['Локальный помощник отвечает по проверенному справочнику, учебному наличию и тарифам. Сообщения не отправляются сотрудникам или внешней модели.','Жергиликтүү жардамчы текшерилген маалымдама, окуу фонду жана тарифтер боюнча жооп берет. Билдирүүлөр кызматкерге же тышкы моделге жөнөтүлбөйт.','The local assistant answers using reviewed facts, demo inventory and rates. No messages are sent to hotel staff or an external model.'],
 draftConflict:['У вас уже есть черновик. Проверьте его и добавьте вопрос, если нужно.','Сизде мурунку черновик бар. Аны текшерип, керек болсо суроо кошуңуз.','You already have a draft. Review it and add the question if needed.'],
} satisfies Record<string,readonly [string,string,string]>
export type RecoveryKey=keyof typeof copy
export const recoveryText=(locale:Locale,key:RecoveryKey)=>copy[key][locale==='ru'?0:locale==='ky'?1:2]

