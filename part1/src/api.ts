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
export type Deal = {stage:string,title:string,revision:number,review_required?:string|null,case_revision:number,enabled:boolean,available:Option[],unavailable:Option[],submission_verified:boolean,history:{source:string,target:string,reason:string,revision:number}[]}
export type Chat = {id:string,owner:string|null,mode:string,stage:string,version:number,revision:number,fields:Record<string,unknown>,customer?:string,contacts?:{contact?:string},contact_source?:'case'|'customer'|null,messages:Message[],closed_at?:string,owner_epoch?:number,owner_unavailable?:boolean,
 submission?:string|null,offer?:{id:string,expires_at:string}|null,offer_history?:OfferRecord[],operations?:Operation[],changes?:Change[]}
export type Guest = {id:string,case_id:string,token:string,version:number}
export type Offer = {id:string,total:string,currency:string,expires_at:string}
export type Trace = {path:string[]|null,enabled:boolean,structural?:boolean,stops:{from:string,to:string,reason:string}[]}
export type Expect = 'success'|'blocked'
export type Scenario = {name:string,role:Role,facts:Record<string,string|number|boolean>,submitted:boolean,pending:boolean,unresolved:boolean,disputed:string[],expect:Expect,required:boolean}
export type ScenarioSet = {version:number,confirmed:boolean,scenarios:Scenario[]}
export type Result = {name:string,required:boolean,expect:Expect,ok:boolean,status:string,before?:Trace,after?:Trace,links?:{added:string[][],removed:string[][]}}
export type Comparison = {active:number,revision:number,version:number,confirmed:boolean,previous:Graph|null,results:Result[],failures:string[],warnings:string[]}

export const explain:Record<string,string> = {
 required_route:'Нарушен обязательный сценарий. Проверьте правила процесса.',scenarios_unconfirmed:'Сначала подтвердите набор обязательных сценариев.',reason_required:'Изменилось поведение процесса: укажите обоснование.',stale_scenarios:'Набор сценариев изменён в другой вкладке. Загрузите его заново.',
 unchanged:'Черновик совпадает с действующей версией.',
 denied:'Недостаточно прав или неверный пароль.', not_found:'Объект больше недоступен.',
 stale_revision:'Заявка уже изменилась. Обновите карточку перед повторным решением.',
 stale_draft:'Черновик изменён в другой вкладке. Загрузите сохранённую версию и проверьте правки.',
 operation_unresolved:'Сначала сверьте результат операции.',submission_required:'Нужно подтверждение гостя.',
 interpretation_pending:'Идёт обработка входящего сообщения.',condition_not_met:'Условие перехода не выполнено.',
 missing_fields:'Данные отсутствуют или требуют уточнения.', role_excluded:'Нет права на переход.',
 automation_stopped:'Диалог передан сотруднику, автоматические действия остановлены: гость не может сам запросить расчёт, подтвердить или изменить заявку, новую заявку открыть нельзя.',offer_expired_or_replaced:'Предложение устарело. Запросите новое.',
 not_waiting:'Этот разговор больше не ожидает сотрудника.',owner_available:'Владелец диалога доступен: забирать диалог не нужно.',stale_owner:'Владелец диалога уже сменился. Обновите карточку.',not_human:'Диалог сейчас не у сотрудника.',event_collision:'Это действие уже использовано с другими данными.',
 missing_credentials:'Канал нельзя включить: на сервере не заданы секреты проверки подписи.',verify_token:'Канал нельзя включить: не задан отдельный токен подтверждения адреса.',telegram_secret:'Секрет Telegram должен состоять из 16–256 латинских букв, цифр, _ или -.',account_unavailable:'Этот аккаунт уже подключён.',queue_changed:'Пока вы смотрели, у гостя появились новые сообщения. Обновите очередь.',stale_history:'Переписка изменилась. Обновите очередь.',input_not_awaiting_review:'Сообщение уже разобрано.',already_transferred:'Диалог уже передан сотруднику.',delivery_unresolved:'Результат отправки гостю не подтверждён. Сначала сверьте доставку.',channel_unavailable:'Канал выключен или разговор закрыт.',input_pending:'У гостя есть неразобранные сообщения. Сначала разберите их.',stale_cases:'Число заявок разговора изменилось. Обновите очередь.',case_limit:'В разговоре уже максимальное число заявок.',
 delivery_not_stale:'Отправка ещё идёт меньше двух минут: её нельзя считать зависшей.',delivery_not_unknown:'Доставка уже сверена или не требует сверки. Обновите список.',delivery_in_progress:'В этом разговоре идёт другая отправка. Дождитесь её завершения.',receipt_conflict:'Этот номер квитанции уже привязан к другой доставке.',
 already_submitted:'Заявка уже отправлена.',not_ready:'Заполните все обязательные поля перед отправкой.',handoff_required:'На этом шаге нужен сотрудник: позовите его.',transition_not_allowed:'Из текущего этапа такого перехода нет.',
 target_unavailable:'Этот сотрудник отключён или не состоит в организации: передать ему диалог нельзя.',same_owner:'Диалог уже у этого сотрудника.',stale_due:'Срок уже изменили в другой вкладке. Карточка обновлена — проверьте срок.',accepted_offer_required:'Нет принятой гостем заявки по этому предложению — подтверждать или менять нечего.',operation_exists:'По этой заявке уже есть подтверждение брони или незавершённая операция.',receipt_already_bound:'Этот номер брони уже привязан к другой заявке.',not_stalled:'Операция ещё не зависла: отметить её неопределённой можно через 15 минут после начала.',unresolved_operation_required:'Нет операции с неизвестным исходом, которую нужно разобрать.',case_closed:'Сделка по заявке уже закрыта или разговор завершён.',supplier_decision_required:'Бронь уже подтверждена у поставщика: изменение решается с ним, а не в CRM.',request_under_review:'По заявке уже ждёт решения запрос на отмену или изменение.',request_retired:'Заявка отменена или заменена: действия с ней больше недоступны.',no_active_request:'Нет запроса на отмену или изменение, ожидающего решения.',replacement_consent_required:'Гость ещё не подтвердил изменённую заявку: одобрять пока нечего.',replacement_mismatch:'Изменённая заявка не совпадает с тем, что подтвердил гость. Обновите карточку.',unchanged_request:'Изменение ничего не меняет в заявке.',stale_replacement:'Запрос на изменение уже заменён более новым. Обновите карточку.',missing_replacement_consent:'Гость не подтвердил изменённую заявку.',active_replacement_required:'Нет изменения заявки, ожидающего подтверждения.',contact_unavailable:'Контакт из исходной заявки недоступен.',confirmation_required:'Сначала нужна подтверждённая бронь с номером.',transition:'Такой переход состояния обслуживания недопустим.',rate_limited:'Слишком много запросов. Подождите минуту и повторите.',request_not_available:'Заявка больше не ждёт сотрудника продаж.',submission_unverified:'Подача гостя не подтверждается журналом: взять заявку нельзя. Сообщите администратору.',due_unchanged:'Этот срок уже установлен.',due_limit:'У заявки слишком много изменений срока (не больше 200). Обратитесь к администратору.',note_limit:'У заявки уже 500 заметок — больше добавить нельзя.',thread_closed:'Разговор закрыт.',projection_mismatch:'Заявки разговора назначены разным сотрудникам. Обновите очередь.',
 invalid_profile:'Проверьте правила процесса.',funnel_hidden:'Изменения затрагивают не только процесс.',invalid_input:'Проверьте введённые данные.',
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
   throw Error('Сервер не вернул данные. Проверьте запуск стенда и обновите страницу.')
 }
 const payload=await r.json()
 if(!r.ok)throw new ApiError(payload.error,payload.detail)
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
