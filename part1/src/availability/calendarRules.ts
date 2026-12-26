import {hotelToday,nights,shiftDate} from './rules'
import type {Hold,HoldState,Stay} from './rules'
import type {Locale} from './locale'

/** A night is [date,date + 1). This read-only projection is not a reservation or PMS feed. */
export type NightState='free'|'held'|'confirmed'|'out_of_service'
export type DayCategory={code:string;label:string;capacity:number;total_units:number;in_service_units:number;out_of_service_units:number;free_units:number;held_units:number;confirmed_units:number;out_of_service_active_holds?:number;cancelled_holds?:number;expired_holds?:number}
export type CalendarDay={date:string;categories:DayCategory[]}
export type RoomNight={date:string;state:NightState;hold_id?:string|null}
export type CalendarUnit={code:string;category:string;capacity:number;in_service:boolean;nights:RoomNight[]}
export type LedgerHold=Hold&{created_at:string;version:string;replaces_id?:string|null;replaced_by_id?:string|null}
export type LedgerEvent={action:'hold'|'confirm'|'cancel'|'reschedule';hold_id:string;state?:HoldState;created_at:string;before?:Partial<LedgerHold>;after?:Partial<LedgerHold>}
export type CalendarResponse={source:'local_demo'|'none';status:'known'|'unknown';reason:string;checked_at:string;arrival:string;departure:string;horizon:{start:string;end:string}|null;can_manage:boolean;days:CalendarDay[];units:CalendarUnit[];history:LedgerHold[];history_truncated:boolean;events?:LedgerEvent[];events_truncated?:boolean;events_checked_at?:string}
export type Period={arrival:string;departure:string}
export type ReservationEdit=Stay&{category:string}
export type HistoryFilter='all'|'active'|HoldState
export const spanOf=(r:Period)=>nights({...r,guests:'1'})
export const calendarRange=(arrival=hotelToday(),length=14):Period=>({arrival,departure:shiftDate(arrival,length)})
export const rangeDates=(r:Period)=>{const n=spanOf(r);return Number.isInteger(n)&&n>0&&n<=30?Array.from({length:n},(_,i)=>shiftDate(r.arrival,i)):[]}
export function moveRange(r:Period,direction:-1|1){return calendarRange(shiftDate(r.arrival,direction*spanOf(r)),spanOf(r))}
export function calendarParams(r:Period,category:string){return new URLSearchParams({...r,...(category?{category}:{})}).toString()}
const int=(v:unknown,min=0):v is number=>typeof v==='number'&&Number.isSafeInteger(v)&&v>=min
const text=(v:unknown):v is string=>typeof v==='string'&&v.length>0&&v.length<=200
const date=(s:unknown):s is string=>typeof s==='string'&&!!shiftDate(s,0)
const instant=(s:unknown):s is string=>typeof s==='string'&&Number.isFinite(Date.parse(s))
const maybeId=(s:unknown)=>s==null||text(s)
const states:NightState[]=['free','held','confirmed','out_of_service']
const holdStates:HoldState[]=['held','confirmed','expired','cancelled']
export function safeCalendar(x:CalendarResponse,r:Period,category:string,admin:boolean):boolean{
 const dates=rangeDates(r)
 if(!dates.length||!x||!['local_demo','none'].includes(x.source)||!['known','unknown'].includes(x.status)||!text(x.reason)||x.arrival!==r.arrival||x.departure!==r.departure||!instant(x.checked_at)||typeof x.can_manage!=='boolean'||typeof x.history_truncated!=='boolean'||!Array.isArray(x.days)||!Array.isArray(x.units)||!Array.isArray(x.history))return false
 if(x.horizon!==null&&(!date(x.horizon?.start)||!date(x.horizon?.end)||x.horizon.start>=x.horizon.end))return false
 if(x.events!==undefined&&(!Array.isArray(x.events)||x.events.length>200))return false
 if(!admin&&x.can_manage)return false
 if(!x.can_manage&&x.events?.length)return false
 if(x.status==='unknown')return !x.can_manage&&!x.days.length&&!x.units.length&&!x.history.length
 if(x.source!=='local_demo'||x.days.length!==dates.length||(!x.can_manage&&(x.units.length||x.history.length||x.history_truncated))||x.history.length>100)return false
 const categoryCodes=new Set<string>(),baseline=new Map<string,DayCategory>()
 for(let i=0;i<x.days.length;i++){
  const d=x.days[i];if(!d||d.date!==dates[i]||!Array.isArray(d.categories))return false
  const codes=new Set<string>()
  for(const c of d.categories){
   if(!c||!text(c.code)||!text(c.label)||codes.has(c.code)||(category&&c.code!==category)||!int(c.capacity,1)||![c.total_units,c.in_service_units,c.out_of_service_units,c.free_units,c.held_units,c.confirmed_units].every(v=>int(v))||c.total_units!==c.in_service_units+c.out_of_service_units||c.in_service_units!==c.free_units+c.held_units+c.confirmed_units||![c.out_of_service_active_holds??0,c.cancelled_holds??0,c.expired_holds??0].every(v=>int(v))||(c.out_of_service_active_holds??0)>c.out_of_service_units)return false
   codes.add(c.code);if(i===0){categoryCodes.add(c.code);baseline.set(c.code,c)}else{const b=baseline.get(c.code);if(!b||b.capacity!==c.capacity||b.total_units!==c.total_units)return false}
  }
  if(i>0&&codes.size!==categoryCodes.size)return false
 }
 if(!x.can_manage)return true
 const roomCodes=new Set<string>()
 for(const u of x.units){
  if(!u||!text(u.code)||roomCodes.has(u.code)||!categoryCodes.has(u.category)||(!int(u.capacity,1)||u.capacity>baseline.get(u.category)!.capacity)||typeof u.in_service!=='boolean'||!Array.isArray(u.nights)||u.nights.length!==dates.length)return false
  roomCodes.add(u.code)
  if(!u.nights.every((n,i)=>n&&n.date===dates[i]&&states.includes(n.state)&&maybeId(n.hold_id)&&(n.state==='held'||n.state==='confirmed'||!n.hold_id)&&(u.in_service?n.state!=='out_of_service':n.state==='out_of_service')))return false
 }
 for(const d of x.days){for(const c of d.categories){
  const rows=x.units.filter(u=>u.category===c.code),i=dates.indexOf(d.date)
  if(rows.length!==c.total_units||Math.max(...rows.map(u=>u.capacity))!==c.capacity||rows.filter(u=>u.nights[i].state==='free').length!==c.free_units||rows.filter(u=>u.nights[i].state==='held').length!==c.held_units||rows.filter(u=>u.nights[i].state==='confirmed').length!==c.confirmed_units||rows.filter(u=>u.nights[i].state==='out_of_service').length!==c.out_of_service_units)return false
 }}
 const ids=new Set<string>()
 for(const h of x.history){
  if(!h||!text(h.id)||ids.has(h.id)||!text(h.unit)||!categoryCodes.has(h.category)||!text(h.version)||!holdStates.includes(h.state)||!int(h.guests,1)||!date(h.arrival)||!date(h.departure)||h.arrival>=h.departure||h.arrival>=r.departure||h.departure<=r.arrival||!instant(h.created_at)||!(h.expires_at===null||instant(h.expires_at))||!maybeId(h.replaces_id)||!maybeId(h.replaced_by_id))return false
  ids.add(h.id)
 }
 if(x.events?.some(e=>!e||!['hold','confirm','cancel','reschedule'].includes(e.action)||!text(e.hold_id)||!instant(e.created_at)))return false
 return true
}
export const activeHold=(h:LedgerHold)=>h.state==='held'||h.state==='confirmed'
export function filteredHistory(rows:LedgerHold[],filter:HistoryFilter){
 return rows.filter(h=>filter==='all'||(filter==='active'?activeHold(h):h.state===filter))
}
export function editOf(h:LedgerHold):ReservationEdit{return {arrival:h.arrival,departure:h.departure,guests:String(h.guests),category:h.category}}
export const sameEdit=(h:LedgerHold,v:ReservationEdit)=>h.arrival===v.arrival&&h.departure===v.departure&&h.guests===Number(v.guests)&&h.category===v.category
export function rescheduleBody(h:LedgerHold,v:ReservationEdit,request_id:string){
 if(!activeHold(h)||!text(h.version)||!rangeDates(v).length||!/^([1-8])$/.test(v.guests)||!text(v.category)||sameEdit(h,v))return null
 return {action:'reschedule',hold_id:h.id,expected_state:h.state,expected_version:h.version,arrival:v.arrival,departure:v.departure,guests:Number(v.guests),category:v.category,request_id}
}
export const rescheduleScope=(org:string,member:string,h:LedgerHold,v:ReservationEdit)=>'axon:reschedule:v1:'+JSON.stringify([org,member,h.id,h.version,v.arrival,v.departure,v.guests,v.category])

const copy={
 jumpCalendar:['Перейти к календарю ↓','Календарга өтүү ↓','Go to calendar ↓'],
 jumpSearch:['К поиску номера ↑','Бөлмө издөөсүнө ↑','To room search ↑'],
 pastRecord:['Запись началась в прошлом. Календарь показывает её только для справки.','Жазуу мурда башталган. Календарь аны маалымдоо үчүн гана көрсөтөт.','This record started in the past. It is shown for reference only.'],
 calendarKicker:['03 / Календарь','03 / Календарь','03 / Calendar'],
 title:['Календарь номерного фонда','Бөлмөлөрдүн календары','Room inventory calendar'],
 intro:['Посмотрите каждую ночь по номерам или категориям. Даты выезда не занимают номер.','Ар бир түндү бөлмөлөр же түрлөр боюнча көрүңүз. Кетүү күнү бөлмө ээлебейт.','View each night by room or category. Check-out day does not occupy a room.'],
 start:['Начало периода','Мөөнөттүн башталышы','Period start'],
 window:['Горизонт календаря','Календардын мөөнөтү','Calendar window'],
 previous:['Предыдущий период','Мурунку мөөнөт','Previous period'],
 next:['Следующий период','Кийинки мөөнөт','Next period'],
 today:['Сегодня','Бүгүн','Today'],
 filter:['Фильтр календаря','Календардын чыпкасы','Calendar filter'],
 refresh:['Обновить календарь','Календарды жаңылоо','Refresh calendar'],
 local:['Учебный календарь','Окуу календары','Demo calendar'],
 sourceNone:['Календарный источник не подключён','Календардын булагы кошулган эмес','No calendar source connected'],
 unknown:['По этому периоду нет подтверждённого календаря. Не считайте комнаты ни свободными, ни занятыми.','Бул мөөнөт үчүн ырасталган календарь жок. Бөлмөлөрдү бош же ээлеген деп эсептебеңиз.','There is no verified calendar for this period. Do not assume rooms are free or occupied.'],
 outside:['Период вне границ учебного фонда:','Мөөнөт окуу фондунун чегинен тышкары:','Period is outside the demo ledger:'],
 invalid:['Календарь не удалось проверить.','Календарды текшерүү мүмкүн болбоду.','The calendar could not be verified.'],
 noRows:['В этом фильтре нет записей фонда.','Бул чыпкада фонддун жазуулары жок.','No inventory records in this filter.'],
 employee:['Сводные данные по категориям. Управление резервами и номера комнат доступны только администратору.','Бөлмө түрлөрү боюнча жалпы маалымат. Резервдерди башкаруу жана бөлмө номерлери администраторго гана жеткиликтүү.','Category totals only. Reserve management and room identifiers are available to administrators.'],
 grid:['Сетка по ночам','Түндөрдүн торчосу','Night grid'],
 list:['Список по дням','Күндөрдүн тизмеси','Daily list'],
 scroll:['Горизонтальная прокрутка внутри таблицы; для обычного чтения выберите список по дням.','Таблицанын ичинде туурасынан жылдыруу; кадимки окуу үчүн күндөрдүн тизмесин тандаңыз.','Scroll horizontally inside the table, or choose the daily list for linear reading.'],
 room:['Номер / категория','Бөлмө / түр','Room / category'],
 free:['Свободно','Бош','Free'],
 held:['Удерживается','Кармоодо','Held'],
 confirmed:['Закреплено','Бекитилди','Confirmed'],
 out_of_service:['Не в эксплуатации','Иштебейт','Out of service'],
 cancelled:['Освобождён','Бошотулду','Released'],
 expired:['Время истекло','Мөөнөтү бүттү','Expired'],
 active:['Активные','Активдүү','Active'],
 all:['Все записи','Бардык жазуулар','All records'],
 inService:['В эксплуатации','Иштеп жаткан','In service'],
 noService:['Нет номеров в эксплуатации','Иштеп жаткан бөлмө жок','No rooms in service'],
 history:['Журнал резервов','Резервдер журналы','Reserve history'],
 historyFilter:['Состояние записи','Жазуунун абалы','Record status'],
 historyEmpty:['По выбранному фильтру записей нет.','Тандалган чыпкада жазуу жок.','No reserve records match the filter.'],
 historyLimit:['Показано до 100 записей. Сократите период или выберите категорию.','100гө чейин жазуу көрсөтүлөт. Мөөнөттү кыскартыңыз же түрдү тандаңыз.','Showing up to 100 records. Narrow the window or choose a category.'],
 planNote:['Календарь отражает текущий записанный план, включая прошлые даты в пределах источника, а не факт заселения или выезда.','Календарь булактын чегиндеги өткөн күндөрдү кошкондо учурдагы жазылган планды чагылдырат, келген же кеткен фактыны эмес.','This calendar shows the current recorded plan, including earlier dates within the source, not actual check-ins or check-outs.'],
 anomaly:['На неэксплуатируемые номера есть активные резервы. Перед обещанием гостю проверьте журнал.','Иштебеген бөлмөлөргө активдүү резервдер бар. Конокко убада берерден мурун журналды текшериңиз.','Out-of-service rooms have active reserves. Review the ledger before promising a room.'],
 events:['История операций','Операциялардын тарыхы','Operation history'],
 eventsEmpty:['В выбранном периоде журнал операций не содержит записей.','Тандалган мөөнөттө операциялар журналында жазуу жок.','No operations are recorded for this period.'],
 eventsLimit:['Показано до 200 операций по видимым резервам. Это не полный журнал отеля.','Көрсөтүлгөн резервдер боюнча 200гө чейин операция берилди. Бул мейманкананын толук журналы эмес.','Up to 200 operations for visible reserves. This is not the hotel’s full history.'],
 eventsScope:['Это операции по видимым учебным резервам, не подтверждённое фактическое заселение.','Бул көрсөтүлгөн окуу резервдеринин операциялары, чыныгы келген коноктордун ырасталган маалыматтары эмес.','These are operations for visible demo reserves, not verified actual stays.'],
 event_hold:['Создание','Түзүү','Created'],
 event_confirm:['Закрепление','Бекитүү','Confirmed'],
 event_cancel:['Освобождение','Бошотуу','Released'],
 event_reschedule:['Перенос','Жылдыруу','Rescheduled'],
 demoWarning:['Только учебные записи. Реальные номера, продажи и PMS не изменяются.','Окуу жазуулары гана. Чыныгы бөлмөлөр, сатуулар жана PMS өзгөрбөйт.','Demo records only. No change to real rooms, sales or the PMS.'],
 reschedule:['Перенести резерв','Резервди жылдыруу','Reschedule reserve'],
 moveTitle:['Перенос учебного резерва','Окуу резервин жылдыруу','Reschedule demo reserve'],
 before:['Исходный резерв','Баштапкы резерв','Original reserve'],
 after:['Новые параметры','Жаңы параметрлер','New details'],
 transferHelp:['Сервер повторно проверит вместимость и весь срок. При конфликте исходный резерв сохраняется. Срок удержания не продлевается.','Сервер сыйымдуулукту жана бүткүл мөөнөттү кайра текшерет. Кагылышуу болсо баштапкы резерв сакталат. Кармоонун мөөнөтү узартылбайт.','The server rechecks capacity and the full stay. A conflict leaves the original reserve intact. The hold expiry is not extended.'],
 moveNow:['Подтвердить перенос','Жылдырууну ырастоо','Confirm reschedule'],
 confirmNow:['Закрепить резерв','Резервди бекитүү','Confirm reserve'],
 releaseNow:['Снять резерв','Резервди алып салуу','Release reserve'],
 confirmTitle:['Закрепить учебный резерв?','Окуу резервин бекитебизби?','Confirm demo reserve?'],
 releaseTitle:['Снять учебный резерв?','Окуу резервин алып салабызбы?','Release demo reserve?'],
 unchanged:['Измените хотя бы один параметр.','Кеминде бир параметрди өзгөртүңүз.','Change at least one detail.'],
 moved:['Перенос выполнен на учебном стенде.','Окуу стендинде резерв жылдырылды.','The demo reserve was rescheduled.'],
 repeated:['Сервер вернул ранее зарегистрированную операцию. Сверьте журнал.','Сервер мурда катталган операцияны кайтарды. Журналды текшериңиз.','The server returned an earlier recorded operation. Check the history.'],
 conflict:['Новые даты или категория конфликтуют с фондом. Сервер отклонил перенос; исходный резерв не изменён этой операцией.','Жаңы күндөр же түр фонд менен кагылышат. Сервер жылдырууну четке какты; бул операция баштапкы резервди өзгөрткөн жок.','The new dates or room type conflict with inventory. The server refused this reschedule; this operation left the original reserve unchanged.'],
 changed:['Состояние резерва изменилось. Закройте окно и выберите актуальную запись. Введённые параметры пока сохранены.','Резервдин абалы өзгөрдү. Терезени жаап, учурдагы жазууну тандаңыз. Киргизилген параметрлер азырынча сакталды.','The reserve has changed. Close this window and select the current record. Your entered details are retained for now.'],
 unsure:['Сервер не подтвердил результат. Проверьте журнал или повторите те же параметры; не создавайте новый резерв вслепую.','Сервер натыйжаны ырастаган жок. Журналды текшериңиз же ошол эле параметрлер менен кайталаңыз; жаңы резервди текшербей түзбөңүз.','The server has not confirmed the result. Check the history or retry the same details; do not create a new reserve blindly.'],
 replaced:['Перенесён; связана новая запись','Жылдырылган; жаңы жазуу байланышкан','Rescheduled; linked replacement'],
 fromReserve:['Создан переносом','Жылдыруу аркылуу түзүлгөн','Created by reschedule'],
 linked:['Связь в журнале','Журналдагы байланыш','Linked record in history'],
 deadline:['Удержание до','Кармоо мөөнөтү','Hold until'],
 moreDays:['Период заканчивается перед','Мөөнөт аяктайт','Period ends before'],
} satisfies Record<string,readonly [string,string,string]>
export type CalendarKey=keyof typeof copy
export const ct=(l:Locale,k:CalendarKey)=>copy[k][l==='ru'?0:l==='ky'?1:2]

