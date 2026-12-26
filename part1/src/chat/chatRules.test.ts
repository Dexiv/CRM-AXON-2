import {describe, it, expect} from 'vitest'
import {bubbleOf, cardFrom, choicesOf, consentStep, contactProblem, guestErrorText, lastSeq, mergeGuestMessages,
  messageProblem, parseParams, pendingShown, visitorText, quoteFields, quoteOutcome, staffChatUrl, typingShown} from './chatRules'
import type {ChatView, GuestMessage} from './chatRules'

const message = (seq: number, author = 'client', body = 'текст'): GuestMessage =>
  ({seq, author, body, created_at: '2026-12-26T10:00:00Z'})
const view = (over: Partial<ChatView> = {}): ChatView => ({mode: 'auto', stage: 'intake', interpreting: false, closed_at: null,
  offer: null, fields: {}, messages: [], ...over})

describe('page address', () => {
  it('takes the organization and a known profile, hotel by default', () => {
    expect(parseParams('?org=nomad-lab&profile=sport')).toEqual({org: 'nomad-lab', profile: 'sport'})
    expect(parseParams('?org=nomad-lab')).toEqual({org: 'nomad-lab', profile: 'hotel'})
  })
  it('refuses a missing or odd organization, an unknown profile and repeated parameters', () => {
    expect(parseParams('?org=Steppe_Hostel-2')).toEqual({org: 'Steppe_Hostel-2', profile: 'hotel'})
    for (const search of ['', '?profile=hotel', '?org=', '?org=../api', '?org=Nomad%20Lab', '?org=a/b', '?org=' + 'a'.repeat(101),
      '?org=nomad-lab&profile=flow_x', '?org=nomad-lab&profile=', '?org=a&org=b', '?org=nomad-lab&profile=hotel&profile=sport'])
      expect(parseParams(search), search).toBeNull()
  })
  it('the staff link opens the hotel chat of the organization', () => {
    expect(staffChatUrl('nomad-lab')).toBe('/part1/chat.html?org=nomad-lab&profile=hotel')
    expect(staffChatUrl('steppe hostel')).toBe('/part1/chat.html?org=steppe%20hostel&profile=hotel')
  })
})

describe('bubbles', () => {
  it('labels the visitor, the AI assistant, the employee and system notices', () => {
    expect(bubbleOf(message(1, 'client'))).toEqual({kind: 'guest', label: 'Вы'})
    expect(bubbleOf(message(2, 'assistant'))).toEqual({kind: 'assistant', label: 'ИИ-ассистент'})
    expect(bubbleOf(message(3, 'employee'))).toEqual({kind: 'staff', label: 'Сотрудник'})
    expect(bubbleOf(message(4, 'system'))).toEqual({kind: 'system', label: 'Уведомление'})
    expect(bubbleOf(message(5, 'other'))).toEqual({kind: 'system', label: 'Уведомление'})
  })
})

describe('history', () => {
  it('merges polled pages by sequence without duplicates, in order', () => {
    const merged = mergeGuestMessages([message(1), message(3)], [message(3, 'client', 'новее'), message(2), message(4)])
    expect(merged.map(m => m.seq)).toEqual([1, 2, 3, 4])
    expect(merged[2].body).toBe('новее')
  })
  it('the next cursor is the last known sequence', () => {
    expect(lastSeq([])).toBe(0)
    expect(lastSeq([message(2), message(7)])).toBe(7)
  })
})

describe('message on its way', () => {
  it('is shown until the history has the visitor\'s copy of it', () => {
    expect(pendingShown(null, [message(1)], 1)).toBe(false)
    expect(pendingShown('Привет', [message(1)], 1)).toBe(true)
    expect(pendingShown('Привет', [message(1, 'client', 'Привет')], 1)).toBe(true)
    expect(pendingShown(' Привет ', [message(1), message(2, 'client', 'Привет')], 1)).toBe(false)
    expect(pendingShown('Привет', [message(1), message(2, 'assistant', 'Привет')], 1)).toBe(true)
  })
})

describe('typing line', () => {
  it('shows while a message is being sent or the server interprets one in an assistant-led chat', () => {
    expect(typingShown(true, null)).toBe(true)
    expect(typingShown(false, view({interpreting: true}))).toBe(true)
    expect(typingShown(false, view({interpreting: true, mode: 'human'}))).toBe(false)
    expect(typingShown(false, view())).toBe(false)
    expect(typingShown(false, null)).toBe(false)
  })
})

describe('consent card', () => {
  const offer = {id: 'o1', total: '21600.00', currency: 'KGS', expires_at: '2026-12-26T11:00:00Z'}
  it('follows the server state', () => {
    expect(consentStep(null)).toBe('none')
    expect(consentStep(view())).toBe('calculate')
    expect(consentStep(view({offer}))).toBe('offer')
    expect(consentStep(view({offer, stage: 'requested'}))).toBe('submitted')
    expect(consentStep(view({stage: 'submitted'}))).toBe('submitted')
    expect(consentStep(view({mode: 'waiting', offer}))).toBe('human')
    expect(consentStep(view({mode: 'human'}))).toBe('human')
    expect(consentStep(view({closed_at: '2026-12-26T10:00:00Z', offer}))).toBe('closed')
  })
  it('is prefilled with what the assistant collected', () => {
    const hotel = cardFrom('hotel', {check_in: '2027-01-05', check_out: '2027-01-08', adults: 2, children_ages: 'none', category: 'Twin', rooms: 1})
    expect(hotel).toMatchObject({start: '2027-01-05', end: '2027-01-08', count: '2', category: 'Twin', children: 'none'})
    expect(cardFrom('hotel', {})).toMatchObject({start: '', end: '', count: '2', category: 'Twin', children: 'none'})
    expect(cardFrom('sport', {service: 'swimming', kind: 'membership', participants: 3}))
      .toMatchObject({service: 'swimming', kind: 'membership', count: '3'})
  })
  it('choices come from the profile fields of the opened chat', () => {
    expect(choicesOf([{id: 'category', values: ['Twin', 'Double']}, {id: 'adults'}, {id: 'kind', values: ['class']}]))
      .toEqual({category: ['Twin', 'Double'], kind: ['class']})
    expect(choicesOf(undefined)).toEqual({})
  })
  it('builds the hotel quote like the guest form, one room', () => {
    const card = {...cardFrom('hotel', {}), start: '2027-01-05', end: '2027-01-08', count: '2', children: ' '}
    expect(quoteFields('hotel', card, {category: ['Twin']})).toEqual({fields: {category: 'Twin', adults: 2, rooms: 1,
      children_ages: 'none', check_in: '2027-01-05', check_out: '2027-01-08'}})
  })
  it('refuses a hotel quote with wrong dates, guests or category', () => {
    const card = {...cardFrom('hotel', {}), start: '2027-01-05', end: '2027-01-08'}
    expect(quoteFields('hotel', {...card, end: '2027-01-05'}, {})).toEqual({error: 'Дата выезда должна быть позже даты заезда.'})
    expect(quoteFields('hotel', {...card, start: ''}, {})).toEqual({error: 'Укажите даты заезда и выезда.'})
    expect(quoteFields('hotel', {...card, count: '0'}, {})).toEqual({error: 'Взрослых: целое число от 1 до 12.'})
    expect(quoteFields('hotel', {...card, count: '2.5'}, {})).toEqual({error: 'Взрослых: целое число от 1 до 12.'})
    expect(quoteFields('hotel', {...card, category: 'Suite'}, {category: ['Twin']})).toEqual({error: 'Выберите категорию из списка.'})
    expect(quoteFields('hotel', {...card, children: 'x'.repeat(24)}, {})).toEqual({error: 'Возраст детей: не длиннее 23 символов.'})
  })
  it('builds the sport quote with the session only for a class', () => {
    const card = {...cardFrom('sport', {}), service: 'yoga', kind: 'class', session: ' slot-1 ', count: '2'}
    expect(quoteFields('sport', card, {})).toEqual({fields: {kind: 'class', participants: 2, service: 'yoga', session_id: 'slot-1'}})
    expect(quoteFields('sport', {...card, kind: 'membership'}, {})).toEqual({fields: {kind: 'membership', participants: 2, service: 'yoga'}})
    expect(quoteFields('sport', {...card, session: ''}, {})).toEqual({error: 'Укажите код занятия.'})
    expect(quoteFields('sport', {...card, count: '9'}, {})).toEqual({error: 'Участников: целое число от 1 до 8.'})
  })
  it('explains a quote without an offer', () => {
    const offer = {id: 'o', total: '1', currency: 'KGS', expires_at: '2027-01-01T00:00:00Z'}
    expect(quoteOutcome({offer})).toEqual({offer})
    expect(quoteOutcome({reason: 'package_dates'})).toEqual({error: 'Условия пакета требуют проверки. Можно оставить даты и уточнить варианты в чате.'})
    expect(quoteOutcome({reason: 'sales_closed'})).toEqual({error: 'Продажа этого варианта не подтверждена. Уточните варианты на те же даты.'})
    expect(quoteOutcome({})).toEqual({error: 'Предложение не найдено. Проверьте даты и число гостей или напишите вопрос в чат.'})
  })
})

describe('visitor input', () => {
  it('a message is not empty and fits the core limit', () => {
    expect(messageProblem('  ')).toBe('Напишите сообщение.')
    expect(messageProblem('a'.repeat(8001))).toBe('Сообщение не длиннее 8000 символов.')
    expect(messageProblem(' Привет ')).toBeNull()
  })
  it('a contact is required and short', () => {
    expect(contactProblem(' ')).toBe('Укажите телефон или почту для связи.')
    expect(contactProblem('x'.repeat(101))).toBe('Контакт не длиннее 100 символов.')
    expect(contactProblem('guest@example.invalid')).toBeNull()
  })
})

describe('failures without a server answer', () => {
  it('a network failure and a page instead of data are told in the visitor\'s words', () => {
    expect(visitorText(new TypeError('Failed to fetch'))).toBe('Нет связи с сервером. Проверьте интернет и повторите.')
    expect(visitorText(Error('Сервер не вернул данные. Проверьте запуск стенда и обновите страницу.')))
      .toBe('Сервер временно недоступен. Повторите через минуту.')
    expect(visitorText(Error('Укажите код занятия.'))).toBe('Укажите код занятия.')
    expect(visitorText('x')).toBe('Проверьте соединение и повторите.')
  })
})

describe('refusals for the visitor', () => {
  it('speaks to the visitor, not to staff', () => {
    expect(guestErrorText('denied', 'x')).toBe('Доступ к этому чату закрыт или истёк. Новое сообщение откроет новый чат.')
    expect(guestErrorText('not_found', 'x')).toBe('Чат недоступен. Проверьте ссылку на страницу чата.')
    expect(guestErrorText('automation_stopped', 'x')).toBe('Диалог ведёт сотрудник: расчёт и подтверждение теперь оформляет он. Напишите ему в чат.')
    expect(guestErrorText('interpretation_pending', 'x')).toBe('Ассистент ещё отвечает на прошлое сообщение. Подождите несколько секунд.')
    expect(guestErrorText('rate_limited', 'Слишком много запросов.')).toBe('Слишком много запросов.')
    expect(guestErrorText('other', 'Пояснение сервера')).toBe('Пояснение сервера')
  })
})
