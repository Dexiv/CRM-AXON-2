import type {Code,Graph} from './api'

export const labels:Record<string,string>={first:'Первый граф',blocked:'Нет пути',lost:'Путь потерян',same:'Путь сохранён',gained:'Новый доступ',rerouted:'Другой маршрут',access_changed:'Изменены доступные переходы',incompatible:'Пример несовместим'}
export const samples=['Сотрудник · подтверждено','Администратор · подтверждено','Нет подтверждения','Сообщение в обработке','Операция не завершена']
export const roles:Record<string,string>={employee:'Сотрудник',admin:'Администратор'}
export const stageNames:Record<string,string>={new:'Новые',work:'В работе',wait:'Ожидание',lost:'Отказ',done:'Обработаны'}
export const modeName:Record<string,string>={waiting:'Ждёт сотрудника',human:'У сотрудника',auto:'Автоматически'}
export const title=(g:Graph,id:string)=>g.stages.find(s=>s.id===id)?.title||id
export type Run=(job:()=>Promise<void>)=>void
export type Props={code:Code,run:Run,fetch?:Run}
export type Tab='process'|'guest'|'dialogues'|'cases'|'summary'|'channels'|'customers'|'team'
