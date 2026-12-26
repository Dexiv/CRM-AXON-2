import {describe, expect, it} from 'vitest'
import {findSections, permitted, sectionTitle} from './navigation'

describe('role-scoped workspace navigation',()=>{
 const admin=permitted({role:'admin',experiment:null})
 const employee=permitted({role:'employee',experiment:null})
 it('exposes eight distinct screens to the administrator and four operations to staff',()=>{
  expect(new Set(admin.map(x=>x.id)).size).toBe(8)
  expect(employee.map(x=>x.id)).toEqual(['dialogues','cases','customers','summary'])
 })
 it('restricts both navigation and search during a controlled experiment',()=>{
  const locked=permitted({role:'admin',experiment:{task:'A',interface:'wizard',code:'hotel'}})
  expect(locked.map(e=>e.id)).toEqual(['process'])
  expect(findSections(locked,'команда')).toEqual([])
 })
 it('matches Russian names and task hints without exposing disallowed screens',()=>{
  expect(findSections(employee,'  кЛиЕнТЫ  ').map(e=>e.id)).toEqual(['customers'])
  expect(findSections(employee,'очередь').map(e=>e.id)).toEqual(['cases'])
  expect(findSections(employee,'бизнес-процесс')).toEqual([])
  expect(findSections(admin,'  ')).toEqual(admin)
  expect(sectionTitle('cases')).toBe('Заявки')
 })
})
