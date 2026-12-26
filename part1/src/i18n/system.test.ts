import {describe,it,expect} from 'vitest'
import {systemText} from './system'

describe('application-owned message translation',()=>{
 it('localizes only known system notices and recognizes stored language variants',()=>{
  expect(systemText('Сотрудник принял диалог.','en')).toBe('A staff member accepted the conversation.')
  expect(systemText('A staff member accepted the conversation.','ky')).toBe('Кызматкер диалогду кабыл алды.')
  expect(systemText('Кызматкер диалогду кабыл алды.','ru')).toBe('Сотрудник принял диалог.')
  expect(systemText('Создана заявка №17','en')).toBe('Request #17 created')
 })
 it('preserves unknown message text and dynamic counts',()=>{
  expect(systemText('Синтетическая нестандартная запись','en')).toBe('Синтетическая нестандартная запись')
  expect(systemText('После ручной сверки сообщения №12 сняты с отправки ответы сотрудника (2) и ассистента (3). Проверьте переписку перед новым ответом.','en')).toContain('staff replies (2) and assistant replies (3)')
 })
})
