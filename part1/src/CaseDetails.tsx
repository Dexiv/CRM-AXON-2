import type {Chat, Deal, Role} from './api'
import {modeName} from './shared'
import {authorLabel, changeLine, collectionLabel, confirmation, expired, offerLines, ownerLabel, splitMessages, visibleFields} from './caseCard'
import type {Form} from './caseCard'
import {unconfirmedContact} from './contacts'

const FIELDS: Record<string, string> = {adults: 'Взрослых', rooms: 'Номеров', children_ages: 'Дети', category: 'Категория',
  check_in: 'Заезд', check_out: 'Выезд', kind: 'Тип услуги', service: 'Услуга', participants: 'Участников', session_id: 'Занятие'}
const OPERATIONS: Record<string, string> = {pending: 'ожидает результата', unknown: 'результат не известен', succeeded: 'выполнена', failed: 'не выполнена'}

/** The live offer comes from the server (chat.offer, empty once replaced or invalid); the history only tells when it was. */
function offerStatus(chat: Chat) {
  const last = chat.offer_history?.[0]
  if (!last) return 'Предложения не было'
  const until = new Date(last.expires_at).toLocaleString('ru-RU')
  if (chat.offer?.id === last.id && !expired(last, Date.now())) return 'до ' + until + ' · действует'
  if (chat.stage === 'requested') return 'до ' + until + ' · принято гостем'
  return 'до ' + until + (expired(last, Date.now()) ? ' · истекло' : ' · больше не действует')
}

type Props = {chat: Chat, deal: Deal, form?: Form, version: number, me: string, role: Role}

/** C03: collection state, dialogue mode, deal stage, version, owner, confirmation and offer expiry, each on its own line. */
export function CaseSummary({chat, deal, form, version, me, role}: Props) {
  const offer = chat.offer_history?.[0]
  const state = confirmation({mode: chat.mode, stage: chat.stage, verified: !!deal.submission_verified, submission: chat.submission,
    operations: chat.operations, available: deal.enabled ? deal.available : [], unavailable: deal.enabled ? deal.unavailable : []})
  const mayRead = role === 'admin' || chat.owner === me
  const fields = visibleFields(chat.fields, form, FIELDS, mayRead)
  const typed = unconfirmedContact(chat.fields, chat.contact_source, form?.schema, mayRead)
  return <>
    <dl className="facts" aria-label="Состояние заявки">
      <dt>Состояние сбора</dt><dd>{collectionLabel(chat.stage, form)}</dd>
      <dt>Режим диалога</dt><dd>{modeName[chat.mode] ?? chat.mode}</dd>
      <dt>Этап сделки</dt><dd>{deal.enabled ? deal.title : 'Воронка в этой версии не настроена'}{deal.review_required ? ' · нужен пересмотр: подача после отказа' : ''}</dd>
      <dt>Версия</dt><dd>v{version}</dd>
      <dt>Владелец диалога</dt><dd>{ownerLabel(chat.owner, me)}</dd>
      <dt>Подтверждение</dt><dd>{state.verified ? 'Подача подтверждена' : 'Нет подтверждения'}</dd>
      <dt>Срок предложения</dt><dd>{offerStatus(chat)}</dd>
    </dl>
    {typed && <div className="line">{typed.label}<b>{typed.value}</b>
      <small>Гость указал его до принятия заявки; сервер не считает его контактом заявки.</small></div>}
    {!state.verified && <section className="confirm" aria-label="Почему нет подтверждения">
      <b>Почему нет подтверждения</b><small>{state.reason}</small>
      <ol>{state.order.map(step => <li key={step}>{step}</li>)}</ol></section>}
    <details><summary>Данные заявки · {fields.length}</summary>
      {!fields.length && <small>Гость ещё не заполнил данные.</small>}
      {fields.map(f => <div key={f.key} className="line">{f.label}{f.private ? ' · приватное поле, ассистенту не передаётся' : ''}<b>{f.value}</b></div>)}</details>
    {offer && <details><summary>Расчёт AXON · {offer.total} {offer.currency}</summary>
      {offerLines(offer).map(([k, v]) => <div key={k} className="line">{k}<b>{v}</b></div>)}
      {(chat.operations ?? []).map(o => <div key={o.id} className="line">Результат подачи ({o.kind})<b>{OPERATIONS[o.state] ?? o.state}</b></div>)}
      <small>Учебный расчёт по каталогу профиля. Он не доказывает оплату или бронь.</small></details>}
  </>
}

/** Actions on the case, the correspondence and service notes: three separate lists. */
export function CaseLog({chat, form}: {chat: Chat, form?: Form}) {
  const stageName = (id: string) => collectionLabel(id, form)
  const {dialogue, notes} = splitMessages(chat.messages)
  const changes = chat.changes ?? []
  return <>
    <details><summary>История действий по заявке · {changes.length}</summary>
      {changes.map((c, i) => <p key={i}><small>{new Date(c.created_at).toLocaleString('ru-RU')}</small> {changeLine(c, stageName)}</p>)}</details>
    <details><summary>Переписка · {dialogue.length}</summary>
      {!dialogue.length && <small>Сообщений гостя и ответов пока нет.</small>}
      {dialogue.map(m => <p key={m.seq}><b>{authorLabel(m.author)}</b> · {m.body}</p>)}</details>
    <details><summary>Служебные записи · {notes.length}</summary>
      {notes.map(m => <p key={m.seq}><small>{m.body}</small></p>)}</details>
  </>
}
