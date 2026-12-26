import {describe,it,expect} from 'vitest'
import type {Graph} from './api'
import {matchingResult,retainExample,usedFields} from './rehearsalRules'
import type {Example,RehearsalResult} from './rehearsalRules'
const g:Graph={initial:'new',stages:[{id:'new',title:'New',kind:'open'},{id:'done',title:'Done',kind:'completed'}],transitions:[{from:'new',to:'done',roles:['admin'],fields:['category'],when:{field:'kind',equals:'class'},evidence:'submitted',reason_required:false}]}
const ex:Example={stage:'new',role:'employee',facts:{category:'Twin',kind:'class',contact:'private@example.invalid'},submitted:false,pending:false,unresolved:false,disputed:['contact','category'],reason_supplied:false}
describe('rehearsal evidence boundary',()=>{
 it('keeps only known public facts referenced by current stage and drops removed-stage values',()=>{
  expect(usedFields(g,'new')).toEqual(['category','kind'])
  expect(retainExample(ex,g,['category','kind'])).toMatchObject({facts:{category:'Twin',kind:'class'},disputed:['category']})
  expect(retainExample({...ex,stage:'done'},g,['category','kind'])).toMatchObject({facts:{},disputed:[]})
  expect(retainExample({...ex,stage:'gone'},g,['category'])).toMatchObject({stage:'new',facts:{category:'Twin'},disputed:['category']})
 })
 it('refuses result from another draft revision/role/stage, malformed or missing coverage',()=>{
  const row:RehearsalResult={simulation:true,stage:'new',role:'employee',active:2,revision:3,transitions:[{from:'new',to:'done',title:'Done',kind:'completed',status:'blocked',blocked_by:'role_excluded',roles:['admin'],evidence:'submitted',reason_required:false,missing_fields:[],when:null}]}
  expect(matchingResult(row,ex,g,3,2)).toBe(true)
  expect(matchingResult({...row,role:'admin'},ex,g,3,2)).toBe(false)
  expect(matchingResult({...row,revision:4},ex,g,3,2)).toBe(false)
  expect(matchingResult({...row,active:1},ex,g,3,2)).toBe(false)
  expect(matchingResult({...row,transitions:[]},ex,g,3,2)).toBe(false)
 })
})
