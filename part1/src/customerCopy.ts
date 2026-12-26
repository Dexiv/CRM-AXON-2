import type {Locale} from './i18n/locale'
import {getLocale} from './i18n/locale'
const copy = {
  history:['История обращений','Өтүнүчтөрдүн тарыхы','Request history'],
  historyFor:['История клиента','Кардардын тарыхы','Customer history'],
  loadedChats:['Загружено разговоров: ','Жүктөлгөн сүйлөшүүлөр: ','Conversations loaded: '],
  loadedCases:[' · заявок: ',' · өтүнүчтөр: ',' · requests: '],
  noCases:['Доступных заявок пока нет.','Азырынча жеткиликтүү өтүнүч жок.','No accessible requests yet.'],
  retry:['Повторить загрузку','Кайра жүктөө','Retry loading'],
  failed:['Данные не загрузились. Попробуйте снова.','Маалымат жүктөлгөн жок. Кайра аракет кылыңыз.','Data could not be loaded. Try again.'],
  refresh:['Обновить справочник','Справочниктин маалыматын жаңыртуу','Refresh directory'],
  conflict:['Клиент изменён в другой вкладке. Ваш черновик сохранён. Сравните с текущей записью перед повторным сохранением.','Кардар башка өтмөктө өзгөргөн. Сиздин черновик сакталды. Кайра сактоодон мурун учурдагы маалымат менен салыштырыңыз.','The customer changed in another tab. Your draft is preserved. Review the current record before saving again.'],
  stored:['Текущая запись','Учурдагы жазуу','Current record'],
  useStored:['Загрузить текущие данные','Учурдагы маалыматты алуу','Use current data'],
  keepMine:['Оставить мой черновик','Менин черновигимди калтыруу','Keep my draft'],
  acceptDraft:['Черновик сохранён. Нажмите «Сохранить», чтобы применить его к текущей версии.','Черновик сакталды. Учурдагы версияга колдонуу үчүн «Сактоо» басыңыз.','Draft retained. Select Save to apply it to the current version.'],
  accessChanged:['Права доступа изменились. Скрытые данные удалены с экрана.','Кирүү укуктары өзгөрдү. Жашыруун маалымат экрандан алынды.','Access changed. Restricted data has been removed from the screen.'],
  closed:['Разговор закрыт','Сүйлөшүү жабык','Conversation closed'],
  routeHint:['Открытие заявки переключит рабочий профиль, если это необходимо.','Өтүнүчтү ачканда зарыл болсо иш профили өзгөрөт.','Opening a request switches to its workspace profile if necessary.'],
} as const
export function customerText(key:keyof typeof copy, locale:Locale=getLocale()) {
  return copy[key][locale==='ru'?0:locale==='ky'?1:2]
}
