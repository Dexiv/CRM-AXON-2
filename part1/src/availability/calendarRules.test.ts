import {describe,it,expect} from 'vitest'
import {calendarRange,editOf,filteredHistory,moveRange,rangeDates,rescheduleBody,rescheduleScope,safeCalendar,sameEdit} from './calendarRules'
import type {CalendarResponse,DayCategory,LedgerHold} from './calendarRules'
const range={arrival:'2027-01-01',departure:'2027-01-03'}
const checked='2026-12-30T12:00:00Z'
const c:DayCategory={code:'comfort',label:'Comfort',capacity:3,total_units:2,in_service_units:1,out_of_service_units:1,free_units:0,held_units:1,confirmed_units:0}
const h:LedgerHold={id:'held1',unit:'C1',category:'comfort',arrival:range.arrival,departure:range.departure,guests:2,state:'held',created_at:checked,expires_at:'2026-12-30T12:15:00Z',version:'held1:held'}
const known:CalendarResponse={source:'local_demo',status:'known',reason:'checked',checked_at:checked,...range,horizon:{start:'2026-12-29',end:'2027-06-29'},can_manage:true,days:rangeDates(range).map(date=>({date,categories:[c]})),units:[
 {code:'C1',category:'comfort',capacity:3,in_service:true,nights:rangeDates(range).map(date=>({date,state:'held',hold_id:'held1'}))},
 {code:'C2',category:'comfort',capacity:2,in_service:false,nights:rangeDates(range).map(date=>({date,state:'out_of_service'}))}
],history:[h],history_truncated:false,events:[{action:'hold',hold_id:'held1',created_at:checked}]}
describe('bounded room calendar',()=>{
 it('uses half-open date ranges and UTC day arithmetic across year/month and leap day',()=>{
  expect(rangeDates(calendarRange('2026-12-29',7))).toEqual(['2026-12-29','2026-12-30','2026-12-31','2027-01-01','2027-01-02','2027-01-03','2027-01-04'])
  expect(rangeDates(calendarRange('2028-02-28',3))).toEqual(['2028-02-28','2028-02-29','2028-03-01'])
  expect(rangeDates(calendarRange('2027-02-29',7))).toEqual([])
  expect(rangeDates(calendarRange('2027-02-28',31))).toEqual([])
  expect(moveRange(calendarRange('2026-12-29',7),1)).toEqual(calendarRange('2027-01-05',7))
 })
 it('validates local admin calendar and refuses mismatched or inconsistent cells',()=>{
  expect(safeCalendar(known,range,'comfort',true)).toBe(true)
  expect(safeCalendar(known,range,'family',true)).toBe(false)
  expect(safeCalendar(known,calendarRange('2027-01-02',2),'comfort',true)).toBe(false)
  expect(safeCalendar({...known,days:[{...known.days[0],categories:[{...c,free_units:1}]},known.days[1]]},range,'comfort',true)).toBe(false)
  expect(safeCalendar({...known,units:[{...known.units[0],nights:[{date:range.arrival,state:'free'},known.units[0].nights[1]]},known.units[1]]},range,'comfort',true)).toBe(false)
 })
 it('employee accepts only category counts, rejects leaked units/history/event ids',()=>{
  const aggregate={...known,can_manage:false,units:[],history:[],events:[]}
  expect(safeCalendar(aggregate,range,'comfort',false)).toBe(true)
  expect(safeCalendar(known,range,'comfort',false)).toBe(false)
  expect(safeCalendar({...aggregate,units:known.units},range,'comfort',false)).toBe(false)
  expect(safeCalendar({...aggregate,history:[h]},range,'comfort',false)).toBe(false)
  expect(safeCalendar({...aggregate,events:known.events},range,'comfort',false)).toBe(false)
 })
 it('unknown is not zero availability',()=>{
  const unknown:CalendarResponse={...known,source:'none',status:'unknown',reason:'no_source',can_manage:false,days:[],units:[],history:[],events:[],horizon:null}
  expect(safeCalendar(unknown,range,'comfort',true)).toBe(true)
  expect(safeCalendar({...unknown,days:known.days},range,'comfort',true)).toBe(false)
  expect(safeCalendar({...known,source:'none'},range,'comfort',true)).toBe(false)
 })
 it('history filters reflect current lifecycle, including expired and cancelled',()=>{
  const all=[h,{...h,id:'2',state:'confirmed' as const},{...h,id:'3',state:'expired' as const},{...h,id:'4',state:'cancelled' as const}]
  expect(filteredHistory(all,'active').map(x=>x.id)).toEqual(['held1','2'])
  expect(filteredHistory(all,'all')).toHaveLength(4);expect(filteredHistory(all,'expired')[0].id).toBe('3')
 })
 it('reschedule is explicit, uses immutable version and exact request scope, never mutates original',()=>{
  const original=editOf(h),next={...original,arrival:'2027-01-03',departure:'2027-01-05'}
  expect(sameEdit(h,original)).toBe(true);expect(rescheduleBody(h,original,'request')).toBeNull()
  expect(rescheduleBody({...h,state:'expired'},next,'request')).toBeNull()
  expect(rescheduleBody(h,next,'request')).toEqual({action:'reschedule',hold_id:h.id,expected_state:'held',expected_version:h.version,arrival:next.arrival,departure:next.departure,guests:2,category:'comfort',request_id:'request'})
  expect(rescheduleScope('a','member',h,next)).toBe(rescheduleScope('a','member',h,next))
  expect(rescheduleScope('b','member',h,next)).not.toBe(rescheduleScope('a','member',h,next));expect(rescheduleScope('a','member',{...h,version:'new'},next)).not.toBe(rescheduleScope('a','member',h,next))
  expect(h.arrival).toBe(range.arrival)
 })
})

