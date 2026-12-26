import {describe,it,expect} from 'vitest'
import type {User,Notifications} from '../api'
import type {ChannelInfo} from '../channelRules'
import {channelSnapshot,configState,countsOf,currentMembership,defaultProfile,defaultSection,destination,taskSnapshot} from './workspaceRules'
import {findSections,permitted} from './navigation'
const user:User={member:'a',name:'demo',organization:'Nomad Lab',role:'admin',arrival:'2027-01-01',profiles:[{code:'hotel',title:'Hotel',schema:1},{code:'sport',title:'Sport',schema:1}],experiment:null}
const channel:ChannelInfo={id:'test1',provider:'telegram',account:'123',profile:'sport',enabled:false,review_topics:false,guest_choices:true,collect_seconds:2,callback:'/api/hook/',verification_configured:false,token_configured:false}
describe('tenant/profile scoped workspace',()=>{
 it('retains valid profile routes but rejects unlisted profiles and role-excluded management',()=>{
  expect(destination(user,'hotel','cases','sport')).toEqual({tab:'cases',profile:'sport'})
  expect(destination(user,'sport','inventory')).toEqual({tab:'cases',profile:'sport'})
  expect(destination(user,'hotel','cases','foreign')).toBeNull()
  expect(destination({...user,role:'employee'},'hotel','team')).toBeNull()
  expect(destination({...user,role:'employee'},'hotel','dialogues')).toEqual({tab:'dialogues',profile:'hotel'})
 })
 it('chooses the experiment profile and prevents navigation out of controlled study scope',()=>{
  const exp:User={...user,experiment:{task:'B',interface:'direct',code:'sport'}}
  expect(defaultSection(exp)).toBe('process');expect(defaultProfile(exp)).toBe('sport')
  expect(destination(exp,'sport','process','hotel')).toBeNull()
  expect(destination(exp,'sport','cases')).toBeNull()
  expect(defaultSection({...user,role:'employee'})).toBe('cases')
  expect(defaultProfile({...user,profiles:[]})).toBe('')
 })
 it('updates only confirmed current membership role and preserves other organisation visibility',()=>{
  const list=[{slug:'nomad-lab',name:'Nomad Lab',role:'admin' as const},{slug:'steppe-hostel',name:'Steppe Hostel',role:'employee' as const}]
  expect(currentMembership(list,'nomad-lab',{...user,role:'employee'})).toEqual([{...list[0],role:'employee'},list[1]])
  expect(list[0].role).toBe('admin')
 })
 it('searches mixed language aliases without bypassing permission',()=>{
  expect(findSections(permitted(user,'sport'),'workflow').map(x=>x.id)).toEqual(['process'])
  expect(findSections(permitted({...user,role:'employee'},'hotel'),'integration')).toEqual([])
  expect(findSections(permitted(user,'hotel'),'календарь').map(x=>x.id)).toEqual(['inventory'])
 })
})
describe('explicit status evidence',()=>{
 it('distinguishes disabled, missing credentials and enabled configuration; does not infer connectivity',()=>{
  const limited={...channel,id:'test2',enabled:true},enabled={...channel,id:'test3',enabled:true,verification_configured:true,token_configured:true}
  expect(configState(channel)).toBe('disabled');expect(configState(limited)).toBe('limited');expect(configState(enabled)).toBe('enabled')
  expect(channelSnapshot([channel,limited,enabled])).toBe(true)
  expect(countsOf([channel,limited,enabled])).toEqual({records:3,enabled:2,missing:2,limited:1})
  expect(channelSnapshot([channel,channel])).toBe(false)
  expect(channelSnapshot([{...channel,collect_seconds:8}])).toBe(false)
 })
 it('accepts verified zeros but not missing/malformed task counts or another record shape',()=>{
  const blank:Notifications={assigned:0,overdue:0,handed:[]}
  expect(taskSnapshot(blank)).toBe(true)
  expect(taskSnapshot({...blank,overdue:1})).toBe(false)
  expect(taskSnapshot({...blank,assigned:-1})).toBe(false)
  expect(taskSnapshot({...blank,handed:[{chat_id:'x',cases:1,by:null,created_at:'invalid'}]})).toBe(false)
  expect(taskSnapshot({...blank,assigned:2,overdue:1,handed:[{chat_id:'x',cases:1,by:'staff',created_at:'2026-12-26T12:00:00Z'}]})).toBe(true)
 })
})

