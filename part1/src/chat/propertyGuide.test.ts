import {describe, expect, it} from 'vitest'
import {contactLinks, findSections, officialLink, promptsFor, propertyGuide, reviewedLabel} from './propertyGuide'

const base = {id:'nomad-camp', name:'Nomad Camp', scope:'demo', source:'https://nomadcamp.kg/hotel', reviewed:'2026-12-26',
  contact:{phone:'+996 553 773 333', email:'info@nomadcamp.kg', address:'Кажы-Сай, ул. Керимкул Ата, 347'},
  sections:[{id:'sport', title:'Спорт', body:'Крытый бассейн.', source:'https://nomadcamp.kg/sport'}]}

describe('public hotel guide', () => {
  it('renders only a complete, explicit property response', () => {
    expect(propertyGuide(base)).toEqual(base)
    for (const other of [null, {}, {slug:'nomad-lab'}, {...base, id:'steppe'}, {...base, scope:'live'},
      {...base, sections:null}, {...base, contact:{}}, {...base, sections:[{id:'sport'}]}])
      expect(propertyGuide(other)).toBeNull()
  })
  it('uses the offline view only if the server returns the explicit flag', () => {
    expect(propertyGuide(base)?.chatMode).toBeUndefined()
    expect(propertyGuide({...base, chatMode:'guide-only'})?.chatMode).toBe('guide-only')
    expect(propertyGuide({...base, id:'other-org', chatMode:'guide-only'})).toBeNull()
    expect(propertyGuide({chatMode:'guide-only'})).toBeNull()
  })
  it('searches only local public sections, ignoring case and punctuation', () => {
    const rows = [...base.sections, {...base.sections[0], id:'stay', title:'Номера', body:'Для тёплого отдыха'}]
    expect(findSections(rows,'бАсСеЙн!')).toEqual([rows[0]])
    expect(findSections(rows,'теплого номера')).toEqual([rows[1]])
    expect(findSections(rows,'nothing')).toEqual([])
    expect(findSections(rows,' ')).toEqual(rows)
  })
  it('never converts an untrusted source URL into a link', () => {
    for (const url of [null, '/hotel', '//nomadcamp.kg/contacts', 'tel:456', 'http://nomadcamp.kg',
      'javascript:alert(1)', 'https://nomadcamp.kg.example.org/', 'https://user@nomadcamp.kg/']) {
      expect(officialLink(url)).toBe(false)
      expect(propertyGuide({...base, sections:[{...base.sections[0], source:url}]})).toBeNull()
    }
    expect(officialLink('https://nomadcamp.kg/rooms')).toBe(true)
  })
  it('keeps the first copy of a guide section and retains source order', () => {
    const sections=[...base.sections,...base.sections,{...base.sections[0],id:'stay'}]
    expect(propertyGuide({...base,sections})?.sections.map(s=>s.id)).toEqual(['sport','stay'])
  })
  it('generates contact actions without attaching visitor or message data', () => {
    expect(contactLinks(base.contact)).toEqual({tel:'tel:+996553773333', mail:'mailto:info@nomadcamp.kg'})
    expect(contactLinks({...base.contact, phone:'+9961234567,4', email:'info@nomadcamp.kg?cc=other@example.org'}))
      .toEqual({tel:null, mail:null})
    expect(reviewedLabel('2026-12-26')).toBe('26.12.2026')
    expect(reviewedLabel('2026-02-30')).toBe('')
  })
  it('supplies separate draft starters for hotel and sport', () => {
    expect(promptsFor('hotel')[0][1]).toContain('номер')
    expect(promptsFor('sport')[0][1]).toContain('занятие')
    expect(promptsFor('hotel',true)).toContainEqual(['Трансфер', 'Как организовать трансфер?'])
    expect(promptsFor('sport',true)).toEqual(promptsFor('sport'))
    expect(promptsFor('hotel').every(([label, draft]) => !!label && draft.length > label.length)).toBe(true)
  })
})
