import type {Catalog, ContractMap, FieldSpec} from './terms'
export type Role = 'employee' | 'admin'
export type User = {role: Role, member:string, name:string, arrival:string}
export type Code = 'hotel'|'sport'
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
export type Deal = {stage:string,title:string,revision:number,case_revision:number,enabled:boolean,available:Option[],unavailable:Option[],submission_verified:boolean,history:{source:string,target:string,reason:string,revision:number}[]}
export type Chat = {id:string,owner:string,mode:string,revision:number,fields:Record<string,unknown>,messages:{seq:number,body:string,author:string}[],closed_at?:string}
export type Guest = {id:string,case_id:string,token:string,version:number}
export type Offer = {id:string,total:string,currency:string,expires_at:string}
export type Example = {role:Role,submitted:boolean,unresolved:boolean,pending:boolean,disputed:string[],facts:Record<string,string>}
export type Trace = {path:string[]|null,enabled:boolean,stops:{from:string,to:string,reason:string}[]}
export type Comparison = {active:number,revision:number,previous:Graph,results:{status:string,before?:Trace,after?:Trace}[]}

export const explain:Record<string,string> = {
 required_route:'Не пройдены обязательные примеры. Проверьте права на переходы.',
 unchanged:'Черновик совпадает с действующей версией.',
 denied:'Недостаточно прав или неверный пароль.', not_found:'Объект больше недоступен.',
 stale_revision:'Заявка уже изменилась. Обновите карточку перед повторным решением.',
 stale_draft:'Черновик изменён в другой вкладке. Загрузите сохранённую версию и проверьте правки.',
 operation_unresolved:'Сначала сверьте результат операции.',submission_required:'Нужно подтверждение гостя.',
 interpretation_pending:'Идёт обработка входящего сообщения.',condition_not_met:'Условие перехода не выполнено.',
 missing_fields:'Данные отсутствуют или требуют уточнения.', role_excluded:'Нет права на переход.',
 automation_stopped:'Расчёт остановлен после передачи диалога.',offer_expired_or_replaced:'Предложение устарело. Запросите новое.',
 not_waiting:'Этот разговор больше не ожидает сотрудника.',event_collision:'Это действие уже использовано с другими данными.',
 invalid_profile:'Проверьте правила процесса.',funnel_hidden:'Изменения затрагивают не только процесс.',invalid_input:'Проверьте введённые данные.',
}
let csrf=''
export const root='/api/nomad-lab'
export async function api<T>(url:string,data?:object,token?:string):Promise<T>{
 const headers:Record<string,string>={'Accept':'application/json'}
 if(data) {
   if(!csrf)csrf=(await api<{csrf:string}>('/api/csrf')).csrf
   headers['Content-Type']='application/json'
   headers['X-CSRFToken']=csrf
 }
 if(token)headers['X-Chat-Token']=token
 const r=await fetch(url,{method:data?'POST':'GET',headers,body:data?JSON.stringify(data):undefined,cache:'no-store'})
 if(!r.headers.get('content-type')?.includes('application/json')){
   if(r.status===403)csrf=''
   throw Error('Сервер не вернул данные. Проверьте запуск стенда и обновите страницу.')
 }
 const payload=await r.json()
 if(!r.ok)throw Error([explain[payload.error]||payload.error,payload.detail].filter(Boolean).join(' '))
 if(payload.csrf)csrf=payload.csrf
 return payload as T
}

export function examples(code:Code):Example[]{
 const facts:Record<string,string>=code==='hotel'?{category:'Twin'}:{kind:'class'}
 const employee:Example={role:'employee',facts,submitted:true,unresolved:false,pending:false,disputed:[]}
 return [employee,{...employee,role:'admin'},{...employee,submitted:false},{...employee,pending:true},{...employee,unresolved:true}]
}
