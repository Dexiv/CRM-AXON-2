
import {getLocale,t} from './locale'
import type {Locale} from './locale'

// These are application-authored notices only; call this only when the
// authenticated API identifies the message author as system. Never translate
// arbitrary staff/guest/assistant text, even if it matches a fixed phrase.
const known:readonly (readonly [string,string,string])[]=[
 ["Сотрудник принял диалог.","Кызматкер диалогду кабыл алды.","A staff member accepted the conversation."],
 ["Администратор принял диалог вместо недоступного сотрудника.","Администратор жеткиликсиз кызматкердин ордуна диалогду кабыл алды.","An administrator accepted the conversation for an unavailable staff member."],
 ["Сотрудник завершил диалог.","Кызматкер диалогду аяктады.","A staff member ended the conversation."],
 ["Диалог передан другому сотруднику.","Диалог башка кызматкерге өткөрүлдү.","The conversation was transferred to another staff member."],
 ["Запрос в очереди. Ожидаем сотрудника.","Өтүнүч кезекте. Кызматкер күтүлүүдө.","Your request is in the queue. Waiting for a staff member."],
 ["Не удалось проверить все детали. Сообщение в очереди. Ответ сотрудника появится в этом чате.","Бардык маалыматтарды текшерүү мүмкүн болгон жок. Билдирүү кезекте. Кызматкердин жообу ушул чатта пайда болот.","Could not verify all details. The message is in the queue. A staff member will reply in this chat."],
 ["Не удалось надёжно проверить ответ ассистента. Запрос в очереди. Сотрудник сможет проверить детали в этом чате.","Жардамчы жоопту ишенимдүү текшере алган жок. Өтүнүч кезекке өткөрүлдү. Кызматкер маалыматты ушул чатта тактай алат.","The assistant could not reliably verify an answer. Your request is in the queue for staff review in this chat."],
]
export function systemText(value:string,locale:Locale=getLocale()):string{
 const idx=locale==='ru'?0:locale==='ky'?1:2
 const row=known.find(parts=>parts.some(s=>s===value))
 if(row)return row[idx]
 const made=/^Создана заявка №(\d+)$/.exec(value)
 if(made)return [`Создана заявка №${made[1]}`,`№${made[1]} өтүнмө түзүлдү`,`Request #${made[1]} created`][idx]
 const cleared=/^После ручной сверки сообщения №(\d+) сняты с отправки ответы сотрудника \((\d+)\) и ассистента \((\d+)\)\. Проверьте переписку перед новым ответом\.$/.exec(value)
 if(cleared){const [,seq,staff,assistant]=cleared;return [
   value,
   `№${seq} билдирүү кол менен текшерилгенден кийин кызматкердин (${staff}) жана жардамчынын (${assistant}) жоопторун жөнөтүү токтотулду. Жаңы жооп берерден мурун кат алышууну текшериңиз.`,
   `After manually reviewing message #${seq}, staff replies (${staff}) and assistant replies (${assistant}) were cancelled. Review the conversation before replying again.`
 ][idx]}
 return t(value,locale)
}
