import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
import type {Chat, Deal, Role} from './api'
import {modeName} from './shared'
import {authorLabel, changeLine, collectionLabel, confirmation, expired, offerLines, ownerLabel, splitMessages, visibleFields} from './caseCard'
import type {Form} from './caseCard'
import {unconfirmedContact} from './contacts'
import {w} from './operations/workbench'

const FIELDS: Record<string, string> = {get adults(){return uiText("Взрослых")}, get rooms(){return uiText("Номеров")}, get children_ages(){return uiText("Дети")}, get category(){return uiText("Категория")},
  get check_in(){return uiText("Заезд")}, get check_out(){return uiText("Выезд")}, get kind(){return uiText("Тип услуги")}, get service(){return uiText("Услуга")}, get participants(){return uiText("Участников")}, get session_id(){return uiText("Занятие")}}
const OPERATIONS: Record<string, string> = {get pending(){return uiText("ожидает результата")}, get unknown(){return uiText("результат не известен")}, get succeeded(){return uiText("выполнена")}, get failed(){return uiText("не выполнена")}}

/** The live offer comes from the server (chat.offer, empty once replaced or invalid); the history only tells when it was. */
function offerStatus(chat: Chat) {
  const last = chat.offer_history?.[0]
  if (!last) return uiText("Предложения не было")
  const until = new Date(last.expires_at).toLocaleString(uiFormatLocale())
  if (chat.offer?.id === last.id && !expired(last, Date.now())) return uiText("до ") + until + uiText(" · действует")
  if (chat.stage === 'requested') return uiText("до ") + until + uiText(" · принято гостем")
  return uiText("до ") + until + (expired(last, Date.now()) ? uiText(" · истекло") : uiText(" · больше не действует"))
}

type Props = {chat: Chat, deal: Deal, form?: Form, version: number, me: string, role: Role}

/** C03: collection state, dialogue mode, deal stage, version, owner, confirmation and offer expiry, each on its own line. */
export function CaseSummary({chat, deal, form, version, me, role}: Props) {
  const offer = chat.offer_history?.[0]
  // A stored record ID is not the core's replayed consent proof.
  const state = confirmation({mode: chat.mode, stage: chat.stage, verified: !!deal.submission_verified, submission: deal.enabled?null:chat.submission,
    operations: chat.operations, available: deal.enabled ? deal.available : [], unavailable: deal.enabled ? deal.unavailable : []})
  const mayRead = role === 'admin' || chat.owner === me
  const fields = visibleFields(chat.fields, form, FIELDS, mayRead)
  const typed = unconfirmedContact(chat.fields, chat.contact_source, form?.schema, mayRead)
  return <>
    <dl className="facts" aria-label={uiText("Состояние заявки")}>
      <dt>{uiText("Состояние сбора")}</dt><dd>{collectionLabel(chat.stage, form)}</dd>
      <dt>{uiText("Режим диалога")}</dt><dd>{modeName[chat.mode] ?? chat.mode}</dd>
      <dt>{uiText("Этап сделки")}</dt><dd>{deal.enabled ? deal.title : uiText("Воронка в этой версии не настроена")}{deal.review_required ? uiText(" · нужен пересмотр: подача после отказа") : ''}</dd>
      <dt>{uiText("Версия")}</dt><dd>v{version}</dd>
      <dt>{uiText("Владелец диалога")}</dt><dd>{ownerLabel(chat.owner, me)}</dd>
      <dt>{uiText("Подтверждение")}</dt><dd>{state.verified ? uiText("Подача подтверждена") : uiText("Нет подтверждения")}</dd>
      <dt>{uiText("Срок предложения")}</dt><dd>{offerStatus(chat)}</dd>
    </dl>
    {typed && <div className="line">{typed.label}<b>{typed.value}</b>
      <small>{uiText("Гость указал его до принятия заявки; сервер не считает его контактом заявки.")}</small></div>}
    {!state.verified && <section className="confirm" aria-label={uiText("Почему нет подтверждения")}>
      <b>{uiText("Почему нет подтверждения")}</b><small>{chat.submission&&!deal.submission_verified?w('notProof'):state.reason}</small>
      <ol>{state.order.map(step => <li key={step}>{step}</li>)}</ol></section>}
    <details><summary>{uiText("Данные заявки · ")}{fields.length}</summary>
      {!fields.length && <small>{uiText("Гость ещё не заполнил данные.")}</small>}
      {fields.map(f => <div key={f.key} className="line">{f.label}{f.private ? uiText(" · приватное поле, ассистенту не передаётся") : ''}<b>{f.value}</b></div>)}</details>
    {offer && <details><summary>{uiText("Расчёт AXON · ")}{offer.total} {offer.currency}</summary>
      {offerLines(offer).map(([k, v]) => <div key={k} className="line">{k}<b>{v}</b></div>)}
      {(chat.operations ?? []).map(o => <div key={o.id} className="line">{uiText("Результат подачи (")}{o.kind})<b>{OPERATIONS[o.state] ?? o.state}</b></div>)}
      <small>{uiText("Учебный расчёт по каталогу профиля. Он не доказывает оплату или бронь.")}</small></details>}
  </>
}

/** Actions on the case, the correspondence and service notes: three separate lists. */
export function CaseLog({chat, form}: {chat: Chat, form?: Form}) {
  const stageName = (id: string) => collectionLabel(id, form)
  const {dialogue, notes} = splitMessages(chat.messages)
  const changes = chat.changes ?? []
  return <>
    <details id="case-log-actions" tabIndex={-1}><summary>{uiText("История действий по заявке · ")}{changes.length}</summary>
      {changes.map((c, i) => <p key={i}><small>{new Date(c.created_at).toLocaleString(uiFormatLocale())}</small> {changeLine(c, stageName)}</p>)}</details>
    <details id="case-log-dialogue" tabIndex={-1}><summary>{uiText("Переписка · ")}{dialogue.length}</summary>
      {!dialogue.length && <small>{uiText("Сообщений гостя и ответов пока нет.")}</small>}
      {dialogue.map(m => <p key={m.seq}><b>{authorLabel(m.author)}</b> · {m.body}</p>)}</details>
    <details><summary>{uiText("Служебные записи · ")}{notes.length}</summary>
      {notes.map(m => <p key={m.seq}><small>{m.body}</small></p>)}</details>
  </>
}
