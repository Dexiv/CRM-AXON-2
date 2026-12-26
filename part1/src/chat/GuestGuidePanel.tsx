import {useState} from 'react'
import {useChatCopy,chatFormats} from './chatCopy'
import {ChatIcon} from './ChatIcon'
import {contactLinks, findSections, reviewedLabel} from './propertyGuide'
import type {GuideSection, PropertyGuide} from './propertyGuide'

/** Original landscape, no third-party asset or tracking request in a guest conversation. */
export function LakeLandscape() {
  return <svg className="wc-landscape" viewBox="0 0 400 132" preserveAspectRatio="xMidYMax slice" aria-hidden="true" focusable="false">
    <circle cx="287" cy="52" r="25" fill="#eac16e"/>
    <path d="m0 77 34-12 19 4 41-25 18 8 17-4 20 9 35-24 11 5 28-15 33 29 16-5 39 19 23-14 32 10 34-20v82H0Z" fill="#83928a"/>
    <path d="m0 72 28 11 43-9 26-18 21 9 27-14 16 3 18 16 29-10 45 24 31-12 20 9 35-22 15 9 46-7v65H0Z" fill="#45645e"/>
    <path d="M0 91c43-3 92 1 128-2 61-6 94-4 130-1 52 4 95 1 142-3v47H0Z" fill="#93aba0"/>
    <g fill="none" stroke="#ece5c6" opacity=".65" strokeLinecap="round">
      <path d="M213 91c20-1 36-1 53 0m-26 4h44m-94 3h35m31 5h43m-81 4h38m-99 9h46m98-7h36"/>
    </g>
    <path d="M0 88c41-8 67 3 100 9 21 4 53 3 82 10-61-3-85 4-119 8-28 3-44 3-63 7Z" fill="#273f3a"/>
    <path d="M0 112c28-1 54-6 81-6-30 5-52 10-81 11Z" fill="#b1b394"/>
  </svg>
}

function ContactLinks({guide}: {guide: PropertyGuide}) {
  const {t}=useChatCopy()
  const links = contactLinks(guide.contact)
  return <div className="wc-contact-links">
    {links.tel && <a href={links.tel} aria-label={t('Позвонить в отель: ') + guide.contact.phone}>{guide.contact.phone}</a>}
    {links.mail && <a href={links.mail} aria-label={t('Написать в отель: ') + guide.contact.email}>{guide.contact.email}</a>}
  </div>
}

function Topics({guide, sections, contact=true, reveal=false}: {
  guide:PropertyGuide, sections:GuideSection[], contact?:boolean, reveal?:boolean
}) {
  const {t}=useChatCopy()
  return <div className="wc-facts">{sections.map(s => <details key={s.id} open={reveal || undefined}>
    <summary><span className="wc-fact-number" aria-hidden="true">{String(guide.sections.indexOf(s)+1).padStart(2,'0')}</span>
      <span>{t(s.title)}</span><ChatIcon name="down" size={16}/></summary>
    <div><p>{t(s.body)}</p>{contact && s.id === 'arrival' && <ContactLinks guide={guide}/>}
      <a href={s.source} target="_blank" rel="noopener noreferrer">{t('Подробнее на сайте')}<span className="sr-only">: {t(s.title)}</span> <ChatIcon name="external" size={13}/></a></div>
  </details>)}</div>
}

/** A useful guest entry point in a local demonstration with all external integrations disabled. */
export function GuideSearch({guide}: {guide:PropertyGuide}) {
  const {t}=useChatCopy()
  const [query, setQuery] = useState('')
  const localized = guide.sections.map(s=>({...s,title:t(s.title),body:t(s.body)}))
  const matching = new Set([...findSections(guide.sections,query),...findSections(localized,query)].map(s=>s.id))
  const sections = guide.sections.filter(s=>matching.has(s.id))
  return <section className="wc-guide-search wc-thread" aria-labelledby="wc-find-heading">
    <h2 id="wc-find-heading"><ChatIcon name="book" size={21}/> {t('Найти в справочнике')}</h2>
    <label htmlFor="wc-find">{t('Что хотите узнать?')}</label>
    <div className="wc-find-field"><input type="search" id="wc-find" value={query} onChange={e => setQuery(e.target.value)}
      placeholder={t('Например, бассейн или трансфер')} autoComplete="off" maxLength={100}/>
      {query && <button type="button" onClick={() => {setQuery(''); document.getElementById('wc-find')?.focus()}}>{t('Очистить')}</button>}</div>
    <p className="wc-search-result" role="status">{query.trim()
      ? sections.length ? t('Найдено тем: ') + sections.length : t('Такой темы нет. Попробуйте другое слово или откройте официальный сайт.')
      : t('Выберите тему ниже или введите ключевое слово.')}</p>
    <Topics guide={guide} sections={sections} contact={false} reveal={!!query.trim()}/>
  </section>
}

export function GuestGuide({guide, showTopics=true}: {guide:PropertyGuide, showTopics?:boolean}) {
  const {t,locale}=useChatCopy()
  const reviewed = reviewedLabel(guide.reviewed)
  return <aside className="wc-guide" id="wc-guide" aria-labelledby="wc-guide-title" tabIndex={-1}>
    <div className="wc-postcard">
      <div className="wc-postcard-top"><span>{t('Путеводитель гостя')}</span><ChatIcon name="book" size={17}/></div>
      <h2 id="wc-guide-title">{t('Южный берег')}<br/>{t('Иссык-Куля')}</h2>
      <LakeLandscape/>
    </div>
    <div className="wc-guide-copy">
      <h3>{showTopics ? t('О комплексе') : t('Контакты отеля')}</h3>
      {showTopics ? <><p>{t('Информация с сайта ')}{guide.name}{t('. Раскройте интересующую тему.')}</p>
        <Topics guide={guide} sections={guide.sections}/></> : <p>{t('Уточните у отеля стоимость и доступность на ваши даты.')}</p>}
      <address className="wc-address"><ChatIcon name="pin" size={18}/><span>{guide.contact.address}</span></address>
      {!showTopics && <ContactLinks guide={guide}/>}
      {reviewed && <p className="wc-reviewed">{t('Сведения проверены: ')}<time dateTime={guide.reviewed}>{locale==='ru'?reviewed:new Intl.DateTimeFormat(chatFormats[locale],{dateStyle:'medium',timeZone:'UTC'}).format(new Date(guide.reviewed+'T00:00:00Z'))}</time></p>}
      <a className="wc-official" href={guide.source} target="_blank" rel="noopener noreferrer">{t('Официальный сайт')} <ChatIcon name="external" size={15}/></a>
    </div>
  </aside>
}
