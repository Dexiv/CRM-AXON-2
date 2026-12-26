import {useLocale,t as globalCopy} from '../i18n/locale'
import type {Locale} from '../i18n/locale'

// Localized, application-owned interface copy. Guest/staff messages are untouched.
const messages:Record<string, readonly [string,string]> = {
 "гостиницы": [
  "мейманкана",
  "hotel"
 ],
 "спортклуба": [
  "спорт клубу",
  "sports club"
 ],
 "Завершить чат": [
  "Чатты аяктоо",
  "End chat"
 ],
 "Завершить чат?": [
  "Чатты аяктайсызбы?",
  "End chat?"
 ],
 "Переписка закроется на этой странице, вернуться к ней будет нельзя. Поданная заявка не отменится.": [
  "Бул беттеги кат алышуу жабылат, кайра кайтуу мүмкүн болбойт. Берилген арыз жокко чыгарылбайт.",
  "This conversation will close on this page and cannot be reopened. Any submitted request is not cancelled."
 ],
 "Отмена": [
  "Жокко чыгаруу",
  "Cancel"
 ],
 "Новое сообщение": [
  "Жаңы билдирүү",
  "New message"
 ],
 "Подставить вопрос без отправки": [
  "Суроону жөнөтпөй киргизүү",
  "Insert a question without sending"
 ],
 "Подставить вопрос, не отправляя": [
  "Суроону жөнөтпөй киргизүү",
  "Fill in question, do not send"
 ],
 "Сообщение": [
  "Билдирүү",
  "Message"
 ],
 "Напишите сообщение…": [
  "Билдирүү жазыңыз…",
  "Write a message…"
 ],
 "Отправить сообщение": [
  "Билдирүү жөнөтүү",
  "Send message"
 ],
 "Отправить": [
  "Жөнөтүү",
  "Send"
 ],
 "Enter — отправить · Shift+Enter — перенос строки": [
  "Enter — жөнөтүү · Shift+Enter — жаңы сап",
  "Enter — send · Shift+Enter — new line"
 ],
 "Запомнить чат в этом браузере": [
  "Чатты бул браузерде сактоо",
  "Remember chat in this browser"
 ],
 "Можно вернуться после закрытия вкладки в течение суток.": [
  "Өтмөктү жапкандан кийин бир сутка ичинде кайта аласыз.",
  "Return within a day after closing this tab."
 ],
 "Онлайн-чат": [
  "Онлайн чат",
  "Online chat"
 ],
 "Повторить загрузку": [
  "Кайра жүктөө",
  "Retry loading"
 ],
 "Гостевой сервис": [
  "Конокторго кызмат",
  "Guest services"
 ],
 "Загружаем информацию…": [
  "Маалымат жүктөлүүдө…",
  "Loading information…"
 ],
 "Чат закрыт": [
  "Чат жабылды",
  "Chat closed"
 ],
 "Отвечает сотрудник": [
  "Кызматкер жооп берет",
  "Staff member replying"
 ],
 "Ожидание сотрудника": [
  "Кызматкер күтүлүүдө",
  "Waiting for staff"
 ],
 "ИИ-ассистент": [
  "ИИ жардамчы",
  "AI assistant"
 ],
 "Справочник гостя": [
  "Коноктун маалымдамасы",
  "Guest guide"
 ],
 "Путеводитель гостя": [
  "Коноктун колдонмосу",
  "Guest guide"
 ],
 "Путеводитель и чат": [
  "Колдонмо жана чат",
  "Guide and chat"
 ],
 "Онлайн-помощь": [
  "Онлайн жардам",
  "Online assistance"
 ],
 "Контакты отеля": [
  "Мейманкананын байланыштары",
  "Hotel contacts"
 ],
 "Перейти к справочнику": [
  "Маалымдамага өтүү",
  "Skip to the guide"
 ],
 "Перейти к чату": [
  "Чатка өтүү",
  "Skip to the chat"
 ],
 "Справочная для гостей": [
  "Коноктор үчүн маалымат",
  "Guest information"
 ],
 "Справочник работает без ИИ. Свободный диалог с моделью в этом режиме отключён.": [
  "Маалымдама ИИсиз иштейт. Бул режимде модель менен эркин сүйлөшүү өчүрүлгөн.",
  "The guide works without AI. Free conversation with the model is disabled in this mode."
 ],
 "Вам отвечает ИИ-ассистент. Можно позвать сотрудника. Не отправляйте платёжные данные.": [
  "ИИ жардамчы жооп берет. Кызматкерди чакыра аласыз. Төлөм маалыматтарын жөнөтпөңүз.",
  "An AI assistant responds. You can ask for staff assistance. Do not send payment details."
 ],
 "Учебная демонстрация": [
  "Окуу демонстрациясы",
  "Training demo"
 ],
 "Здесь собраны сведения с официального сайта. Бронирование и отправка заявок в отель недоступны.": [
  "Расмий сайттагы маалыматтар берилген. Мейманканага брондоо же арыз жөнөтүү мүмкүн эмес.",
  "Information comes from the official site. Booking and sending requests to the hotel are unavailable."
 ],
 "Справочник основан на сайте отеля. Цены и наличие в чате тестовые, заявка не создаёт реальную бронь.": [
  "Маалымдама мейманкананын сайтына негизделген. Баа жана бош орундар окуу үчүн; арыз чыныгы брондоо эмес.",
  "The guide is based on the hotel's website. Prices and availability are test data; a request does not make a real booking."
 ],
 "Диалог": [
  "Маек",
  "Conversation"
 ],
 "Ассистент печатает…": [
  "Жардамчы жазып жатат…",
  "Assistant is typing…"
 ],
 "Позвать сотрудника": [
  "Кызматкерди чакыруу",
  "Ask for staff"
 ],
 "Gemini настроен": [
  "Gemini жөндөлгөн",
  "Gemini configured"
 ],
 "Свободный диалог с Gemini настроен. Доступность модели не проверена в реальном времени; при сбое можно позвать сотрудника.": [
  "Gemini менен эркин маек жөндөлгөн. Моделдин жеткиликтүүлүгү азыр текшерилген жок; ката болсо кызматкерди чакыра аласыз.",
  "Free conversation with Gemini is configured. Live model health is not verified; if the model fails, ask staff for help."
 ],
 "Модель не настроена или недоступна для этой организации. Чат принимает сообщения, проверяет справочник и наличие; сложные запросы передаются сотруднику. Не отправляйте платёжные данные.": [
  "Бул уюм үчүн модель жөндөлгөн эмес же жеткиликсиз. Чат билдирүүлөрдү кабыл алат, маалымдаманы жана бош орундарды текшерет; татаал сурамдар кызматкерге берилет. Төлөм маалыматтарын жөнөтпөңүз.",
  "A model is not configured or available for this organisation. The chat accepts messages, checks facts and inventory; complex requests go to staff. Do not send payment details."
 ],
 "Справочник и сотрудник": [
  "Маалымдама жана кызматкер",
  "Guide and staff"
 ],
 "Настройка модели неизвестна": [
  "Моделдин жөндөөсү белгисиз",
  "Model configuration unknown"
 ],
 "Вы": [
  "Сиз",
  "You"
 ],
 "Сотрудник": [
  "Кызматкер",
  "Staff"
 ],
 "Уведомление": [
  "Билдирүү",
  "Notice"
 ],
 "Переписка": [
  "Кат алышуу",
  "Conversation history"
 ],
 "отправляется…": [
  "жөнөтүлүүдө…",
  "sending…"
 ],
 "Заезд": [
  "Келүү",
  "Check-in"
 ],
 "Выезд": [
  "Кетүү",
  "Check-out"
 ],
 "Взрослых": [
  "Чоңдор",
  "Adults"
 ],
 "Категория": [
  "Бөлмө түрү",
  "Room type"
 ],
 "Возраст детей": [
  "Балдардын жашы",
  "Children’s ages"
 ],
 "Без детей — оставьте пустым": [
  "Балдар жок болсо бош калтырыңыз",
  "Leave blank if no children"
 ],
 "Услуга": [
  "Кызмат",
  "Service"
 ],
 "Вид услуги": [
  "Кызмат түрү",
  "Service type"
 ],
 "Занятие": [
  "Сабак",
  "Class"
 ],
 "Абонемент": [
  "Абонемент",
  "Membership"
 ],
 "Участников": [
  "Катышуучулар",
  "Participants"
 ],
 "Код занятия": [
  "Сабак коду",
  "Class code"
 ],
 "Заявка подана. Это запись учебного стенда, а не бронь в отеле.": [
  "Арыз берилди. Бул окуу стендиндеги жазуу, мейманканадагы брондоо эмес.",
  "Request submitted. This is a demo record, not a hotel booking."
 ],
 "Заявка подана. Сотрудник свяжется с вами по указанному контакту. Можно продолжать писать в этот чат.": [
  "Арыз берилди. Кызматкер көрсөтүлгөн байланыш аркылуу кайрылат. Бул чатка жаза берсеңиз болот.",
  "Request submitted. Staff will contact you using the details provided. You can keep writing in this chat."
 ],
 "Диалог ведёт сотрудник: заявку он оформит вместе с вами.": [
  "Маекти кызматкер жүргүзөт: арызды сиз менен бирге толтурат.",
  "A staff member leads this conversation and will prepare the request with you."
 ],
 "Рассчитать стоимость и оформить заявку": [
  "Баасын эсептеп, арыз берүү",
  "Calculate price and submit a request"
 ],
 "Расчёт заявки": [
  "Арызды эсептөө",
  "Request estimate"
 ],
 "Проверьте данные для расчёта": [
  "Эсептөө үчүн маалыматты текшериңиз",
  "Review estimate details"
 ],
 "Рассчитать": [
  "Эсептөө",
  "Calculate"
 ],
 "Свернуть": [
  "Жыйноо",
  "Collapse"
 ],
 "Расчёт ни к чему не обязывает. Escape — свернуть.": [
  "Эсептөө милдеттендирбейт. Escape — жыйноо.",
  "The estimate is non-binding. Escape — collapse."
 ],
 "Подтверждение заявки": [
  "Арызды ырастоо",
  "Request confirmation"
 ],
 "Расчёт: ": [
  "Эсеп: ",
  "Estimate: "
 ],
 "Срок предложения истёк — пересчитайте.": [
  "Сунуштун мөөнөтү бүттү — кайра эсептеңиз.",
  "The offer expired — recalculate."
 ],
 "Предложение действует до ": [
  "Сунуш жарактуу: ",
  "Offer valid until "
 ],
 "Телефон или почта для связи": [
  "Байланыш телефону же почта",
  "Contact phone or email"
 ],
 "Нажимая «Подтвердить заявку», вы передаёте эти данные для обработки заявки. Это не оплата и не бронь:": [
  "«Арызды ырастоо» баскычын басып, арызды иштетүүгө ушул маалыматтарды бересиз. Бул төлөм же брондоо эмес:",
  "By selecting Confirm request, you share these details to process the request. This is neither payment nor a booking:"
 ],
 "на стенде используются тестовые цены и наличие. Укажите учебный контакт.": [
  "стендде сыноо баалары жана бош орундар колдонулат. Окуу байланышын көрсөтүңүз.",
  "the demo uses test prices and inventory. Enter a training contact."
 ],
 "сотрудник свяжется с вами и подтвердит детали.": [
  "кызматкер сиз менен байланышып, шарттарды тактайт.",
  "staff will contact you to confirm details."
 ],
 "Подтвердить заявку": [
  "Арызды ырастоо",
  "Confirm request"
 ],
 "Пересчитать": [
  "Кайра эсептөө",
  "Recalculate"
 ],
 "Позвонить в отель: ": [
  "Мейманканага чалуу: ",
  "Call the hotel: "
 ],
 "Написать в отель: ": [
  "Мейманканага жазуу: ",
  "Email the hotel: "
 ],
 "Подробнее на сайте": [
  "Сайттан кененирээк",
  "More on the website"
 ],
 "Найти в справочнике": [
  "Маалымдамадан издөө",
  "Search the guide"
 ],
 "Что хотите узнать?": [
  "Эмне билгиңиз келет?",
  "What would you like to know?"
 ],
 "Например, бассейн или трансфер": [
  "Мисалы, бассейн же трансфер",
  "For example, pool or transfer"
 ],
 "Очистить": [
  "Тазалоо",
  "Clear"
 ],
 "Найдено тем: ": [
  "Табылган темалар: ",
  "Topics found: "
 ],
 "Такой темы нет. Попробуйте другое слово или откройте официальный сайт.": [
  "Мындай тема жок. Башка сөздү жазыңыз же расмий сайтты ачыңыз.",
  "Topic not found. Try a different word or visit the official website."
 ],
 "Выберите тему ниже или введите ключевое слово.": [
  "Төмөнкү теманы тандаңыз же ачкыч сөздү жазыңыз.",
  "Choose a topic below or enter a keyword."
 ],
 "Южный берег": [
  "Түштүк жээк",
  "South shore"
 ],
 "Иссык-Куля": [
  "Ысык-Көл",
  "of Issyk-Kul"
 ],
 "О комплексе": [
  "Комплекс жөнүндө",
  "About the resort"
 ],
 "Информация с сайта ": [
  "Сайттагы маалымат: ",
  "Information from "
 ],
 ". Раскройте интересующую тему.": [
  ". Кызыккан теманы ачыңыз.",
  ". Open the topic you are interested in."
 ],
 "Уточните у отеля стоимость и доступность на ваши даты.": [
  "Өз күндөрүңүзгө баа жана бош орундарды мейманканадан тактаңыз.",
  "Confirm prices and availability for your dates directly with the hotel."
 ],
 "Сведения проверены: ": [
  "Маалымат текшерилген: ",
  "Information reviewed: "
 ],
 "Официальный сайт": [
  "Расмий сайт",
  "Official website"
 ],
 "Неверная ссылка на чат. Откройте чат по ссылке с сайта.": [
  "Чатка шилтеме туура эмес. Чатты сайттагы шилтемеден ачыңыз.",
  "Invalid chat link. Open the chat from the property website."
 ],
 "Чат недоступен. Проверьте ссылку на страницу чата.": [
  "Чат жеткиликсиз. Чаттын шилтемесин текшериңиз.",
  "Chat unavailable. Check the chat page link."
 ],
 "Не удалось загрузить чат. ": [
  "Чат жүктөлгөн жок. ",
  "Could not load chat. "
 ],
 "Переписка восстановлена.": [
  "Кат алышуу калыбына келтирилди.",
  "Conversation restored."
 ],
 "Этот чат уже завершён. Отправьте сообщение ещё раз — откроется новый чат.": [
  "Бул чат аяктаган. Билдирүүнү кайра жөнөтүңүз — жаңы чат ачылат.",
  "This chat has ended. Send again to start a new chat."
 ],
 "Чат завершён. Новое сообщение откроет новый чат.": [
  "Чат аяктады. Жаңы билдирүү жаңы чатты ачат.",
  "Chat ended. A new message starts a new chat."
 ],
 "Доступ к прежнему чату уже истёк. Новое сообщение откроет новый чат.": [
  "Мурунку чатка кирүү мөөнөтү бүттү. Жаңы билдирүү жаңы чатты ачат.",
  "Access to the previous chat expired. A new message starts a new chat."
 ],
 "Укажите даты заезда и выезда.": [
  "Келүү жана кетүү күндөрүн көрсөтүңүз.",
  "Enter check-in and check-out dates."
 ],
 "Дата выезда должна быть позже даты заезда.": [
  "Кетүү күнү келүү күнүнөн кийин болушу керек.",
  "Check-out must be after check-in."
 ],
 "Взрослых: целое число от 1 до 12.": [
  "Чоңдор: 1ден 12ге чейинки бүтүн сан.",
  "Adults: enter a whole number from 1 to 12."
 ],
 "Выберите категорию из списка.": [
  "Тизмеден бөлмө түрүн тандаңыз.",
  "Choose a room type from the list."
 ],
 "Возраст детей: не длиннее 23 символов.": [
  "Балдардын жашы: 23 белгиден ашпасын.",
  "Children’s ages: at most 23 characters."
 ],
 "Участников: целое число от 1 до 8.": [
  "Катышуучулар: 1ден 8ге чейинки бүтүн сан.",
  "Participants: enter a whole number from 1 to 8."
 ],
 "Укажите код занятия.": [
  "Сабак кодун көрсөтүңүз.",
  "Enter the class code."
 ],
 "Код занятия: не длиннее 64 символов.": [
  "Сабак коду: 64 белгиден ашпасын.",
  "Class code: at most 64 characters."
 ],
 "На эти даты действует пакет. Выберите другие даты заезда и выезда.": [
  "Бул күндөрдө пакет колдонулат. Башка келүү жана кетүү күндөрүн тандаңыз.",
  "A package applies to these dates. Choose different check-in and check-out dates."
 ],
 "Продажи на эти даты закрыты. Измените даты.": [
  "Бул күндөргө сатуу жабык. Күндөрдү өзгөртүңүз.",
  "Sales are closed for these dates. Change the dates."
 ],
 "Предложение не найдено. Проверьте даты и число гостей или напишите вопрос в чат.": [
  "Сунуш табылган жок. Күндөрдү жана коноктор санын текшериңиз же чатка суроо жазыңыз.",
  "No offer found. Check the dates and guest count or ask a question in chat."
 ],
 "Напишите сообщение.": [
  "Билдирүү жазыңыз.",
  "Write a message."
 ],
 "Сообщение не длиннее 8000 символов.": [
  "Билдирүү 8000 белгиден ашпасын.",
  "Message may have at most 8000 characters."
 ],
 "Укажите телефон или почту для связи.": [
  "Байланыш телефону же почтаны көрсөтүңүз.",
  "Enter a contact phone or email."
 ],
 "Контакт не длиннее 100 символов.": [
  "Байланыш 100 белгиден ашпасын.",
  "Contact may have at most 100 characters."
 ],
 "Доступ к этому чату закрыт или истёк. Новое сообщение откроет новый чат.": [
  "Бул чатка кирүү жабык же мөөнөтү бүттү. Жаңы билдирүү жаңы чатты ачат.",
  "Access to this chat is closed or expired. A new message starts a new chat."
 ],
 "Диалог ведёт сотрудник: расчёт и подтверждение теперь оформляет он. Напишите ему в чат.": [
  "Маекти кызматкер жүргүзөт: эми эсепти жана ырастоону ал аткарат. Чатка жазыңыз.",
  "A staff member leads the conversation and handles estimates and confirmations. Write in the chat."
 ],
 "Ассистент ещё отвечает на прошлое сообщение. Подождите несколько секунд.": [
  "Жардамчы мурунку билдирүүгө жооп берип жатат. Бир нече секунд күтө туруңуз.",
  "The assistant is still answering your last message. Wait a few seconds."
 ],
 "Диалог уже передан сотруднику: он ответит в этом чате.": [
  "Маек кызматкерге берилген: ал бул чатта жооп берет.",
  "The conversation has already been handed to staff, who will respond here."
 ],
 "Разговор закрыт. Обновите страницу, чтобы начать новый чат.": [
  "Маек жабык. Жаңы чат ачуу үчүн бетти жаңылаңыз.",
  "Conversation closed. Refresh the page to start a new chat."
 ],
 "Проверьте введённые данные.": [
  "Киргизилген маалыматтарды текшериңиз.",
  "Check the information entered."
 ],
 "Нет связи с сервером. Проверьте интернет и повторите.": [
  "Сервер менен байланыш жок. Интернетти текшерип кайра аракет кылыңыз.",
  "No server connection. Check your internet connection and try again."
 ],
 "Сервер временно недоступен. Повторите через минуту.": [
  "Сервер убактылуу жеткиликсиз. Бир мүнөттөн кийин кайра аракет кылыңыз.",
  "Server temporarily unavailable. Try again in a minute."
 ],
 "Проверьте соединение и повторите.": [
  "Байланышты текшерип кайра аракет кылыңыз.",
  "Check the connection and try again."
 ],
 "Подобрать номер": [
  "Бөлмө тандоо",
  "Find a room"
 ],
 "Здравствуйте! Помогите подобрать номер для поездки.": [
  "Саламатсызбы! Сапар үчүн бөлмө тандоого жардам бериңиз.",
  "Hello! Help me choose a room for my trip."
 ],
 "Время заезда": [
  "Кирүү сааты",
  "Check-in time"
 ],
 "Когда заезд?": [
  "Мейманканага качан кирсе болот?",
  "What time is check in?"
 ],
 "Трансфер": [
  "Трансфер",
  "Transfer"
 ],
 "Как организовать трансфер?": [
  "Трансферди кантип уюштуруу керек?",
  "How do I arrange a transfer?"
 ],
 "Семейный отдых": [
  "Үй-бүлөлүк эс алуу",
  "Family holiday"
 ],
 "Какие варианты размещения можно рассмотреть для семьи с детьми?": [
  "Балалуу үй-бүлөгө кандай бөлмө ылайыктуу?",
  "Which rooms are suitable for a family with children?"
 ],
 "Даты и стоимость": [
  "Күндөр жана баа",
  "Dates and price"
 ],
 "Что нужно указать, чтобы уточнить стоимость проживания на мои даты?": [
  "Өз күндөрүмө бааны тактоо үчүн эмне көрсөтүшүм керек?",
  "What details are needed to check the price for my dates?"
 ],
 "Подобрать занятие": [
  "Сабак тандоо",
  "Find a class"
 ],
 "Помогите подобрать занятие.": [
  "Сабак тандоого жардам бериңиз.",
  "Help me choose a class."
 ],
 "Уточнить расписание": [
  "Жадыбалды тактоо",
  "Check timetable"
 ],
 "Как уточнить расписание занятий?": [
  "Сабактардын жадыбалын кантип тактайм?",
  "How can I check the class timetable?"
 ],
 "Стоимость": [
  "Баа",
  "Price"
 ],
 "Как узнать стоимость занятия или абонемента?": [
  "Сабактын же абонементтин баасын кантип билсем болот?",
  "How can I check class or membership prices?"
 ]
}
Object.assign(messages, {
 "Проживание": [
  "Жайгашуу",
  "Accommodation"
 ],
 "На сайте отеля представлены Standard Twin, Standard Double, Comfort и Family. Заезд с 16:00, выезд до 12:00; завтрак, Wi-Fi и парковка включены. Доступность на нужные даты проверяйте у отеля, а не по учебному расчёту в чате.": [
  "Мейманкананын сайтында Standard Twin, Standard Double, Comfort жана Family бөлмөлөрү көрсөтүлгөн. Кирүү 16:00дөн, чыгуу 12:00гө чейин; эртең мененки тамак, Wi-Fi жана унаа токтотуучу жай камтылган. Керектүү күндөргө бош орундарды окуу чатынан эмес, мейманканадан тактаңыз.",
  "The hotel website lists Standard Twin, Standard Double, Comfort and Family. Check-in is from 16:00, check-out by 12:00; breakfast, Wi-Fi and parking are included. Confirm availability for your dates with the hotel, not the demo estimate in chat."
 ],
 "Спорт": [
  "Спорт",
  "Sport"
 ],
 "В комплексе крытый 25-метровый бассейн на шесть дорожек, зал и татами. На территории также играют в падел и футбол.": [
  "Комплексте алты жолчолуу 25 метрлик жабык бассейн, зал жана татами бар. Аймакта падел жана футбол ойносо болот.",
  "The complex has an indoor 25-metre, six-lane pool, a gym and tatami mats. Padel and football are also available on site."
 ],
 "Nomad Cafe": [
  "Nomad Cafe",
  "Nomad Cafe"
 ],
 "В кафе при отеле подают завтраки, обеды и ужины. Меню и варианты питания для групп публикуются в разделе о кафе.": [
  "Мейманкананын кафесинде эртең мененки, түшкү жана кечки тамак берилет. Меню жана топтук тамактануу варианттары кафе бөлүмүндө жарыяланат.",
  "The hotel café serves breakfast, lunch and dinner. Menus and group dining options are published in the café section."
 ],
 "Адрес и связь": [
  "Дарек жана байланыш",
  "Address and contact"
 ],
 "Отель находится на южном берегу Иссык-Куля. Адрес: Кажы-Сай, ул. Керимкул Ата, 347. Телефон для связи с отелем: +996 553 773 333.": [
  "Мейманкана Ысык-Көлдүн түштүк жээгинде жайгашкан. Дареги: Кажы-Сай, Керимкул Ата көчөсү, 347. Байланыш: +996 553 773 333.",
  "The hotel is located on the southern shore of Issyk-Kul. Address: 347 Kerimkul Ata Street, Kaji-Say. Hotel phone: +996 553 773 333."
 ],
 "Дорога и трансфер": [
  "Жол жана трансфер",
  "Travel and transfer"
 ],
 "Маршрут к отелю проходит по южному берегу Иссык-Куля. Трансфер организуют по заявке: детали поездки согласуйте с отелем.": [
  "Мейманканага жол Ысык-Көлдүн түштүк жээги аркылуу өтөт. Трансфер сурам боюнча уюштурулат: сапардын шарттарын мейманкана менен макулдашыңыз.",
  "The route to the hotel follows the southern shore of Issyk-Kul. Transfers are arranged on request; agree trip details with the hotel."
 ]
})
export function chatCopy(locale:Locale, text:string):string {
 if(locale==='ru'||!text)return text
 const local=messages[text]
 if(local)return local[locale==='ky'?0:1]
 const prefix='Не удалось загрузить чат. '
 if(text.startsWith(prefix)&&text.length>prefix.length)return chatCopy(locale,prefix)+chatCopy(locale,text.slice(prefix.length))
 return globalCopy(text,locale)
}
export function useChatCopy(){const locale=useLocale();return {locale,t:(s:string)=>chatCopy(locale,s)}}
export const chatFormats:Record<Locale,string>={ru:'ru-RU',ky:'ky-KG',en:'en-GB'}
export function uiTime(s:string,locale:Locale){const d=new Date(s);return Number.isFinite(+d)?new Intl.DateTimeFormat(chatFormats[locale],{hour:'2-digit',minute:'2-digit',timeZone:'Asia/Bishkek'}).format(d):''}
