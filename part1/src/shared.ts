import {t as uiText} from './i18n/locale'
import type {Code,Graph} from './api'

export const labels:Record<string,string>={get first(){return uiText("Первый граф")},get blocked(){return uiText("Нет пути")},get lost(){return uiText("Путь потерян")},get same(){return uiText("Путь сохранён")},get gained(){return uiText("Новый доступ")},get rerouted(){return uiText("Другой маршрут")},get access_changed(){return uiText("Изменены доступные переходы")},get incompatible(){return uiText("Пример несовместим")}}
export const samples=['Сотрудник · подтверждено','Администратор · подтверждено','Нет подтверждения','Сообщение в обработке','Операция не завершена']
export const roles:Record<string,string>={get employee(){return uiText("Сотрудник")},get admin(){return uiText("Администратор")}}
export const stageNames:Record<string,string>={get new(){return uiText("Новые")},get work(){return uiText("В работе")},get wait(){return uiText("Ожидание")},get lost(){return uiText("Отказ")},get done(){return uiText("Обработаны")}}
export const modeName:Record<string,string>={get waiting(){return uiText("Ждёт сотрудника")},get human(){return uiText("У сотрудника")},get auto(){return uiText("Автоматически")}}
export const title=(g:Graph,id:string)=>g.stages.find(s=>s.id===id)?.title||id
export type Run=(job:()=>Promise<void>)=>void
export type Props={code:Code,run:Run,fetch?:Run}
export type Tab='process'|'guest'|'dialogues'|'cases'|'summary'|'channels'|'customers'|'team'|'inventory'
