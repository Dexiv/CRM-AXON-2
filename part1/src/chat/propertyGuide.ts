/** Public, source-linked guide returned by the organization-aware greeting endpoint.
 * No brand is inferred from a URL parameter, a profile name or a previous chat. */
import type {ChatProfile} from './chatRules'

export type GuideSection = {id: string, title: string, body: string, source: string}
export type PropertyGuide = {
  id: 'nomad-camp', name: string, scope: 'demo' | 'reference', reviewed: string, source: string, chatMode?: 'guide-only',
  contact: {phone: string, email: string, address: string}, sections: GuideSection[]
}

function record(x: unknown): x is Record<string, unknown> { return x != null && typeof x === 'object' }
const nonempty = (v: unknown): v is string => typeof v === 'string' && v.trim().length > 0

/** Only official HTTPS links. Drop a malformed optional guide; the chat remains usable. */
export function officialLink(raw: unknown): raw is string {
  if (!nonempty(raw)) return false
  try {
    const u = new URL(raw)
    return u.origin === 'https://nomadcamp.kg' && !u.username && !u.password
  } catch { return false }
}

export function propertyGuide(value: unknown): PropertyGuide | null {
  if (!record(value) || value.id !== 'nomad-camp' || (value.scope !== 'demo' && value.scope !== 'reference') ||
      !nonempty(value.name) || !officialLink(value.source) || !nonempty(value.reviewed)) return null
  const c = value.contact
  if (!record(c) || !nonempty(c.phone) || !nonempty(c.email) || !nonempty(c.address) || !Array.isArray(value.sections)) return null
  const parsed: GuideSection[] = []
  for (const s of value.sections) {
    if (!record(s) || !nonempty(s.id) || !nonempty(s.title) || !nonempty(s.body) || !officialLink(s.source)) return null
    if (!parsed.some(item => item.id === s.id)) parsed.push({id:s.id, title:s.title, body:s.body, source:s.source})
  }
  return {id:'nomad-camp', name:value.name, scope:value.scope, reviewed:value.reviewed, source:value.source,
    ...(value.chatMode === 'guide-only' ? {chatMode: 'guide-only' as const} : {}),
    contact:{phone:c.phone,email:c.email,address:c.address}, sections:parsed}
}

export function promptsFor(profile: ChatProfile, hasHotelGuide=false) {
  if (hasHotelGuide && profile === 'hotel') return [
    ['Подобрать номер', 'Здравствуйте! Помогите подобрать номер для поездки.'],
    ['Время заезда', 'Когда заезд?'],
    ['Трансфер', 'Как организовать трансфер?']
  ]
  return profile === 'hotel' ? [
    ['Подобрать номер', 'Здравствуйте! Помогите подобрать номер для поездки.'],
    ['Семейный отдых', 'Какие варианты размещения можно рассмотреть для семьи с детьми?'],
    ['Даты и стоимость', 'Что нужно указать, чтобы уточнить стоимость проживания на мои даты?']
  ] : [
    ['Подобрать занятие', 'Помогите подобрать занятие.'],
    ['Уточнить расписание', 'Как уточнить расписание занятий?'],
    ['Стоимость', 'Как узнать стоимость занятия или абонемента?']
  ]
}

/** Strict address-only destinations; no headers, navigation policy or prefilled message. */
export function contactLinks(c: PropertyGuide['contact']) {
  const compact = c.phone.replace(/[()\s-]/g, '')
  return {tel: /^\+[1-9]\d{6,14}$/.test(compact) ? 'tel:' + compact : null,
    mail: /^[a-z\d._+-]+@nomadcamp\.kg$/i.test(c.email) ? 'mailto:' + c.email : null}
}

export function reviewedLabel(raw: string) {
  const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw)
  if (!parts) return ''
  const date = new Date(raw + 'T00:00:00Z')
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === raw
    ? parts[3] + '.' + parts[2] + '.' + parts[1] : ''
}

/** On the offline stand all searching happens locally over source-linked public facts. */
export function findSections(sections: GuideSection[], query: string): GuideSection[] {
  const clean = (s: string) => s.toLocaleLowerCase('ru-RU').replace(/ё/g, 'е')
  const terms = clean(query.trim()).split(/[^\p{L}\p{N}]+/u).filter(Boolean)
  return sections.filter(s => {
    const content = clean(s.title + ' ' + s.body)
    return terms.every(term => content.includes(term))
  })
}
