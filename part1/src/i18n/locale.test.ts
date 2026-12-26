import {afterEach,describe,expect,it} from 'vitest'
import {formatLocale,getLocale,hasTranslation,setLocale,t} from './locale'
import {permitted,sectionTitle,findSections} from '../workspace/navigation'
import {explain} from '../api'
import {roles,modeName} from '../shared'
afterEach(()=>setLocale('ru'))
describe('shared interface locale',()=>{
 it('defaults to Russian and preserves source text that is not a known UI key',()=>{
  setLocale('ru');expect(t('Диалоги')).toBe('Диалоги')
  setLocale('en');expect(t('Персональный комментарий клиента')).toBe('Персональный комментарий клиента')
  expect(t('  Диалоги ')).toBe('  Conversations ')
 })
 it('changes existing static label getters and navigation search without changing IDs or roles',()=>{
  const user={role:'admin' as const,experiment:null};setLocale('ru')
  const rows=permitted(user,'hotel'),ids=rows.map(e=>e.id)
  setLocale('en')
  expect(getLocale()).toBe('en');expect(sectionTitle('dialogues')).toBe('Conversations')
  expect(rows.map(e=>e.id)).toEqual(ids);expect(rows[0].label).toBe('Conversations')
  expect(findSections(rows,'Room inventory').map(e=>e.id)).toEqual(['inventory'])
  expect(roles.admin).toBe('Administrator');expect(modeName.waiting).toBe('Waiting for staff')
  expect(explain.denied).toBe('Insufficient permissions or incorrect password.')
  setLocale('ky');expect(sectionTitle('dialogues')).toBe('Диалогдор');expect(formatLocale()).toBe('ky-KG')
 })
 it('includes operational, editor, channel and workflow dictionary groups',()=>{
  for(const key of ['Диалоги','Шаги мастера','Сохранить настройки','Запрос гостя одобрен и записан в журнал.'])expect(hasTranslation(key),key).toBe(true)
 })
})

