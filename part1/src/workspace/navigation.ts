import {t as uiText,formatLocale} from '../i18n/locale'
import type {User} from '../api'
import type {Tab} from '../shared'
export type Entry = {id:Tab; label:string; hint:string; area:'Операции'|'Управление'}
const entries:Entry[] = [
 {id:'dialogues',get label(){return uiText("Диалоги")},get hint(){return uiText("Переписка, передача и ответы команды")},area:'Операции'},
 {id:'cases',get label(){return uiText("Заявки")},get hint(){return uiText("Очередь, карточки и сроки обращений")},area:'Операции'},
 {id:'customers',get label(){return uiText("Клиенты")},get hint(){return uiText("Контакты и история обращений")},area:'Операции'},
 {id:'inventory',get label(){return uiText("Номерной фонд")},get hint(){return uiText("Наличие, даты проживания и удержания")},area:'Операции'},
 {id:'summary',get label(){return uiText("Сводка")},get hint(){return uiText("Нагрузка команды и итоги работы")},area:'Операции'},
 {id:'process',get label(){return uiText("Бизнес-процесс")},get hint(){return uiText("Воронка, правила и версии профиля")},area:'Управление'},
 {id:'guest',get label(){return uiText("Путь гостя")},get hint(){return uiText("Форма и проверка сценария гостя")},area:'Управление'},
 {id:'channels',get label(){return uiText("Каналы")},get hint(){return uiText("Источники сообщений и доставка")},area:'Управление'},
 {id:'team',get label(){return uiText("Команда")},get hint(){return uiText("Участники организации и доступ")},area:'Управление'},
]
export function permitted(user:Pick<User,'role'|'experiment'>,profile?:string){return entries.filter(e=>(e.id!=='inventory'||profile==='hotel')&&(user.experiment?e.id==='process':user.role==='admin'||e.area==='Операции'))}
export function sectionTitle(id:Tab){return entries.find(e=>e.id===id)!.label}

const aliases:Record<Tab,string>={
 dialogues:'разговор чат сообщение chat inbox conversation messages билдирүү сүйлөшүү кат алышуу',
 cases:'заявка срок просрочка продажа сделка case request deadline overdue deal sales арыз мөөнөт сатуу',
 customers:'клиент гость контакт история customer client guest contact кардар конок байланыш',
 inventory:'номер занятость календарь бронь room availability calendar reservation бөлмө календарь резерв',
 summary:'аналитика отчёт статистика report analytics statistics metrics жыйынтык отчет көрсөткүч',
 process:'воронка процесс версия правила workflow funnel version rules эреже процесс',
 guest:'форма гостя тест сценарий guest form scenario intake конок форма сурам',
 channels:'интеграция канал бот телеграм webhook delivery instagram telegram whatsapp channel bot integration канал жеткирүү',
 team:'сотрудник роль доступ администратор employee role access member admin кызматкер кирүү укук',
}
export function findSections(items:Entry[],query:string) {
 const fold=(s:string)=>s.toLocaleLowerCase(formatLocale()).replace(/[ё]/g,'е').normalize('NFKC').trim()
 const tokens=fold(query).split(/\s+/).filter(Boolean)
 return items.filter(e=>{const haystack=fold(e.label+' '+e.hint+' '+aliases[e.id]);return tokens.every(token=>haystack.includes(token))})
}
