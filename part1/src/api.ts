import {t as uiText,getLocale} from './i18n/locale'
import type {Catalog, ContractMap, FieldSpec} from './terms'
import type {Change, Message, OfferRecord, Operation} from './caseCard'
export type Role = 'employee' | 'admin'
export type Experiment = {task:'A'|'B',interface:'wizard'|'direct',code:Code}
export type User = {role: Role, member:string, name:string, arrival:string, organization:string, profiles:{code:Code,title:string,schema:1|2}[], experiment:Experiment|null}
export type Membership = {slug:string,name:string,role:Role}
/** hotel and sport are adapter profiles (schema v1); a universal schema v2 profile has a flow_… code. */
export type Code = string
export type Stage = {id:string, title:string, kind:'open'|'lost'|'completed'}
export type Edge = {from:string,to:string,roles:Role[],reason_required:boolean,fields:string[],evidence:'none'|'submitted',when?:{field:string,equals:string|boolean}}
export type Graph = {initial:string,stages:Stage[],transitions:Edge[]}
export type Field = {id:string,title:string,type:string,values?:string[]}
export type Config = {profile:{id:string,title:string,adapter:string,schema_version:number,fields:FieldSpec[],[key:string]:unknown},pipeline:Graph,catalog:Catalog,[section:string]:unknown}
export type Version = {number:number,digest:string,created_at?:string,published_by_id?:string|null}
export type Profile = {active:number,revision:number,config:Config,versions:Version[],published:Graph|null,published_config:Config|null,public_fields:Field[],contract:ContractMap}
export type Check = {ok:boolean,error?:string,stages?:string[],revision:number,public_fields?:Field[]}
export type Row = {id:string, chat_id:string, case_number:number, customer:string|null,version:number, mode:string,assignee:string|null,deal_stage:string|null,deal_review:boolean}
export type Option = {to:string,title:string,kind:string,reason_required:boolean,blocked_by?:string}
export type Deal = {stage:string,title:string,kind?:'open'|'lost'|'completed',revision:number,review_required?:string|null,case_revision:number,enabled:boolean,available:Option[],unavailable:Option[],submission_verified:boolean,history:{source:string,target:string,reason:string,revision:number}[]}
export type Chat = {id:string,owner:string|null,mode:string,stage:string,version:number,revision:number,fields:Record<string,unknown>,customer?:string,contacts?:{contact?:string},contact_source?:'case'|'customer'|null,messages:Message[],closed_at?:string,owner_epoch?:number,owner_unavailable?:boolean,interpreting?:boolean,
 submission?:string|null,offer?:{id:string,expires_at:string}|null,offer_history?:OfferRecord[],operations?:Operation[],changes?:Change[]}
export type Guest = {id:string,case_id:string,token:string,version:number}
export type Offer = {id:string,total:string,currency:string,expires_at:string}
export type Trace = {path:string[]|null,enabled:boolean,structural?:boolean,stops:{from:string,to:string,reason:string}[]}
export type Expect = 'success'|'blocked'
export type Scenario = {name:string,role:Role,facts:Record<string,string|number|boolean>,submitted:boolean,pending:boolean,unresolved:boolean,disputed:string[],expect:Expect,required:boolean}
export type ScenarioSet = {version:number,confirmed:boolean,scenarios:Scenario[]}
export type Result = {name:string,required:boolean,expect:Expect,ok:boolean,status:string,before?:Trace,after?:Trace,links?:{added:string[][],removed:string[][]}}
export type Comparison = {active:number,revision:number,version:number,confirmed:boolean,previous:Graph|null,results:Result[],failures:string[],warnings:string[]}

const httpText=(ru:string,ky:string,en:string)=>getLocale()==='ky'?ky:getLocale()==='en'?en:ru
export const explain:Record<string,string> = {
 get csrf_failed(){return httpText("Защита сеанса отклонила запрос. Повторите действие; при необходимости обновите страницу.","Сеанстын коргоосу сурамды четке какты. Аракетти кайталаңыз; керек болсо баракты жаңыртыңыз.","Session protection rejected the request. Retry the action; refresh the page if necessary.")},
 get security_unavailable(){return httpText("Временное ограничение безопасности. Повторите через минуту.","Коопсуздук боюнча убактылуу чектөө. Бир мүнөттөн кийин кайталаңыз.","Temporary security restriction. Try again in a minute.")},
 get required_route(){return uiText("Нарушен обязательный сценарий. Проверьте правила процесса.")},get scenarios_unconfirmed(){return uiText("Сначала подтвердите набор обязательных сценариев.")},get reason_required(){return uiText("Изменилось поведение процесса: укажите обоснование.")},get stale_scenarios(){return uiText("Набор сценариев изменён в другой вкладке. Загрузите его заново.")},
 get unchanged(){return uiText("Черновик совпадает с действующей версией.")},
 get denied(){return uiText("Недостаточно прав или неверный пароль.")}, get not_found(){return uiText("Объект больше недоступен.")},
 get stale_revision(){return uiText("Заявка уже изменилась. Обновите карточку перед повторным решением.")},
 get stale_draft(){return uiText("Черновик изменён в другой вкладке. Загрузите сохранённую версию и проверьте правки.")},
 get operation_unresolved(){return uiText("Сначала сверьте результат операции.")},get submission_required(){return uiText("Нужно подтверждение гостя.")},
 get interpretation_pending(){return uiText("Идёт обработка входящего сообщения.")},get condition_not_met(){return uiText("Условие перехода не выполнено.")},
 get missing_fields(){return uiText("Данные отсутствуют или требуют уточнения.")}, get role_excluded(){return uiText("Нет права на переход.")},
 get automation_stopped(){return uiText("Диалог передан сотруднику, автоматические действия остановлены: гость не может сам запросить расчёт, подтвердить или изменить заявку, новую заявку открыть нельзя.")},get offer_expired_or_replaced(){return uiText("Предложение устарело. Запросите новое.")},
 get not_waiting(){return uiText("Этот разговор больше не ожидает сотрудника.")},get owner_available(){return uiText("Владелец диалога доступен: забирать диалог не нужно.")},get stale_owner(){return uiText("Владелец диалога уже сменился. Обновите карточку.")},get not_human(){return uiText("Диалог сейчас не у сотрудника.")},get event_collision(){return uiText("Это действие уже использовано с другими данными.")},
 get missing_credentials(){return uiText("Канал нельзя включить: на сервере не заданы секреты проверки подписи.")},get verify_token(){return uiText("Канал нельзя включить: не задан отдельный токен подтверждения адреса.")},get telegram_secret(){return uiText("Секрет Telegram должен состоять из 16–256 латинских букв, цифр, _ или -.")},get account_unavailable(){return uiText("Этот аккаунт уже подключён.")},get queue_changed(){return uiText("Пока вы смотрели, у гостя появились новые сообщения. Обновите очередь.")},get stale_history(){return uiText("Переписка изменилась. Обновите очередь.")},get input_not_awaiting_review(){return uiText("Сообщение уже разобрано.")},get already_transferred(){return uiText("Диалог уже передан сотруднику.")},get delivery_unresolved(){return uiText("Результат отправки гостю не подтверждён. Сначала сверьте доставку.")},get channel_unavailable(){return uiText("Канал выключен или разговор закрыт.")},get input_pending(){return uiText("У гостя есть неразобранные сообщения. Сначала разберите их.")},get stale_cases(){return uiText("Число заявок разговора изменилось. Обновите очередь.")},get case_limit(){return uiText("В разговоре уже максимальное число заявок.")},
 get delivery_not_stale(){return uiText("Отправка ещё идёт меньше двух минут: её нельзя считать зависшей.")},get delivery_not_unknown(){return uiText("Доставка уже сверена или не требует сверки. Обновите список.")},get delivery_in_progress(){return uiText("В этом разговоре идёт другая отправка. Дождитесь её завершения.")},get receipt_conflict(){return uiText("Этот номер квитанции уже привязан к другой доставке.")},
 get already_submitted(){return uiText("Заявка уже отправлена.")},get not_ready(){return uiText("Заполните все обязательные поля перед отправкой.")},get handoff_required(){return uiText("На этом шаге нужен сотрудник: позовите его.")},get transition_not_allowed(){return uiText("Из текущего этапа такого перехода нет.")},
 get target_unavailable(){return uiText("Этот сотрудник отключён или не состоит в организации: передать ему диалог нельзя.")},get same_owner(){return uiText("Диалог уже у этого сотрудника.")},get stale_due(){return uiText("Срок уже изменили в другой вкладке. Карточка обновлена — проверьте срок.")},get accepted_offer_required(){return uiText("Нет принятой гостем заявки по этому предложению — подтверждать или менять нечего.")},get operation_exists(){return uiText("По этой заявке уже есть подтверждение брони или незавершённая операция.")},get receipt_already_bound(){return uiText("Этот номер брони уже привязан к другой заявке.")},get not_stalled(){return uiText("Операция ещё не зависла: отметить её неопределённой можно через 15 минут после начала.")},get unresolved_operation_required(){return uiText("Нет операции с неизвестным исходом, которую нужно разобрать.")},get case_closed(){return uiText("Сделка по заявке уже закрыта или разговор завершён.")},get supplier_decision_required(){return uiText("Бронь уже подтверждена у поставщика: изменение решается с ним, а не в CRM.")},get request_under_review(){return uiText("По заявке уже ждёт решения запрос на отмену или изменение.")},get request_retired(){return uiText("Заявка отменена или заменена: действия с ней больше недоступны.")},get no_active_request(){return uiText("Нет запроса на отмену или изменение, ожидающего решения.")},get replacement_consent_required(){return uiText("Гость ещё не подтвердил изменённую заявку: одобрять пока нечего.")},get replacement_mismatch(){return uiText("Изменённая заявка не совпадает с тем, что подтвердил гость. Обновите карточку.")},get unchanged_request(){return uiText("Изменение ничего не меняет в заявке.")},get stale_replacement(){return uiText("Запрос на изменение уже заменён более новым. Обновите карточку.")},get missing_replacement_consent(){return uiText("Гость не подтвердил изменённую заявку.")},get active_replacement_required(){return uiText("Нет изменения заявки, ожидающего подтверждения.")},get contact_unavailable(){return uiText("Контакт из исходной заявки недоступен.")},get confirmation_required(){return uiText("Сначала нужна подтверждённая бронь с номером.")},get transition(){return uiText("Такой переход состояния обслуживания недопустим.")},get rate_limited(){return uiText("Слишком много запросов. Подождите минуту и повторите.")},get request_not_available(){return uiText("Заявка больше не ждёт сотрудника продаж.")},get submission_unverified(){return uiText("Подача гостя не подтверждается журналом: взять заявку нельзя. Сообщите администратору.")},get due_unchanged(){return uiText("Этот срок уже установлен.")},get due_limit(){return uiText("У заявки слишком много изменений срока (не больше 200). Обратитесь к администратору.")},get note_limit(){return uiText("У заявки уже 500 заметок — больше добавить нельзя.")},get thread_closed(){return uiText("Разговор закрыт.")},get projection_mismatch(){return uiText("Заявки разговора назначены разным сотрудникам. Обновите очередь.")},
 get invalid_profile(){return uiText("Проверьте правила процесса.")},get funnel_hidden(){return uiText("Изменения затрагивают не только процесс.")},get invalid_input(){return uiText("Проверьте введённые данные.")},
}
/** A refused request: the server's error code, its Russian explanation and optional detail. */
export class ApiError extends Error {
 code:string
 detail?:string
 constructor(code:string,detail?:string){
  // A code the page does not know is explained by the server (E01, E04): its detail is the message.
  super(explain[code]?[explain[code],detail].filter(Boolean).join(' '):detail||code)
  this.code=code;this.detail=detail
 }
}
let csrf=''
export let root='/api/nomad-lab'
let controller=new AbortController()
/** Scopes every later request to an organization. Requests are routed by slug, data by membership. */
export function setOrganization(slug:string){root='/api/'+slug}
/** Rejects requests still in flight, so a late answer cannot land on another organization's screen. */
export function abortPending(){controller.abort();controller=new AbortController()}
export async function api<T>(url:string,data?:object,token?:string):Promise<T>{
 const headers:Record<string,string>={'Accept':'application/json'}
 if(data) {
   if(!csrf)csrf=(await api<{csrf:string}>('/api/csrf')).csrf
   headers['Content-Type']='application/json'
   headers['X-CSRFToken']=csrf
 }
 if(token)headers['X-Chat-Token']=token
 const r=await fetch(url,{method:data?'POST':'GET',headers,body:data?JSON.stringify(data):undefined,cache:'no-store',signal:controller.signal})
 if(!r.headers.get('content-type')?.includes('application/json')){
   if(r.status===403)csrf=''
   throw Error(uiText("Сервер не вернул данные. Проверьте запуск стенда и обновите страницу."))
 }
 const payload=await r.json()
 if(!r.ok){
   if(payload.error==="csrf_failed")csrf=''
   throw new ApiError(payload.error,payload.detail)
 }
 if(payload.csrf)csrf=payload.csrf
 return payload as T
}

export type VersionInfo = {number:number,digest:string,created_at:string,author:string|null,note:string|null,rollback_from:number|null,composition:{pipeline:Graph|null,catalog:Catalog,fields:FieldSpec[]}}
export type Versions = {active:number|null,versions:VersionInfo[]}

/** E03: service records of a case. Notes are for the team only. */
export type Note = {id:string,author:string|null,created_at:string,text:string}
export type CaseService = {case_id:string,due:string|null,due_version:number,due_by:string|null,overdue:boolean,notes:Note[]}
export type Notifications = {assigned:number,overdue:number,handed:{chat_id:string,cases:number,by:string|null,created_at:string}[]}
/** E05: one conversation of a transfer and its result. */
export type TransferCase = {id:string,case_number:number}
export type Conversation = {chat_id:string,mode:string,owner:string|null,owner_name:string|null,owner_epoch:number,cases:TransferCase[]}
export type TransferResult = Partial<Conversation> & {chat_id:string,ok:boolean,error?:string,duplicate?:boolean,cancelled?:number}
export type Member = {id:string,name:string,role:Role}
/** E06 */
export type Totals = {count:number,totals:Record<string,string>,truncated?:boolean,unverifiable?:number}
export type Load = {member:string,name:string,role:Role,cases:number,open:number,overdue:number}
export type SummaryData = {total:number,role:Role,by_stage:{stage:string|null,title:string,count:number}[],by_mode:Record<string,number>,overdue:number,money:{offered:Totals,confirmed:Totals,booked?:{count:number}},workload:Load[]|null}
