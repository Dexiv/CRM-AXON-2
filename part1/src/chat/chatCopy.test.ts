import {describe,expect,it} from 'vitest'
import {chatCopy,uiTime} from './chatCopy'
import {promptsFor} from './propertyGuide'
import {bubbleOf,quoteFields} from './chatRules'

describe('guest shared locale copy',()=>{
  it('localizes composer controls and starter drafts without sending or altering underlying data',()=>{
    for(const locale of ['ru','en','ky'] as const) {
      expect(chatCopy(locale,'Отправить сообщение')).toBeTruthy()
      for (const profile of ['hotel','sport'] as const)
        for(const [label,text] of promptsFor(profile,true)) {
          expect(chatCopy(locale,label)).not.toBe('')
          expect(chatCopy(locale,text).length).toBeGreaterThan(3)
        }
    }
    expect(chatCopy('en','Отправить сообщение')).toBe('Send message')
    expect(chatCopy('ky','Новое сообщение')).toBe('Жаңы билдирүү')
    expect(chatCopy('en','Когда заезд?')).toBe('What time is check in?')
  })
  it('leaves authored text, names and stored payloads unchanged',()=>{
    const m={seq:1,author:'client',body:'Мой текст & test',created_at:'2026-12-26T10:00:00Z'}
    expect(chatCopy('en',bubbleOf(m).label)).toBe('You')
    expect(m.body).toBe('Мой текст & test')
    expect(chatCopy('ky',m.body)).toBe(m.body)
    const result=quoteFields('hotel',{start:'2027-01-01',end:'2027-01-03',count:'2',category:'Twin',children:'none',service:'',kind:'',session:''},{})
    expect(result).toMatchObject({fields:{category:'Twin',adults:2,children_ages:'none'}})
  })
  it('keeps unknown provider and failed requests distinct; uses Bishkek time',()=>{
    expect(chatCopy('en','Справочник и сотрудник')).toBe('Guide and staff')
    expect(chatCopy('en','Настройка модели неизвестна')).toBe('Model configuration unknown')
    expect(chatCopy('en','Gemini настроен')).toBe('Gemini configured')
    expect(chatCopy('en','Не удалось загрузить чат. Проверьте соединение и повторите.')).toBe('Could not load chat. Check the connection and try again.')
    expect(uiTime('2026-12-26T10:00:00Z','en')).toBe('16:00')
  })
})
