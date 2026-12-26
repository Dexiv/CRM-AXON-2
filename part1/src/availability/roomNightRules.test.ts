import {describe,expect,it} from 'vitest'
import {safeRoomNights,validPeriod} from './roomNightRules'

const p={arrival:'2027-01-01',departure:'2027-01-02'}
const unknown={...p,nights:1,status:'unknown',source:'none',reason:'no_source',counts:null,actual_occupancy_rate:null,revenue:null,days:[],categories:[],confirmed_ratio:null,blocked_ratio:null}
const row=(free:number,held:number,confirmed:number,out:number)=>({gross:free+held+confirmed+out,supply:free+held+confirmed,out_of_service:out,free,held,confirmed})
const c=(code:string,counts:ReturnType<typeof row>)=>({code,counts,confirmed_ratio:counts.supply?counts.confirmed/counts.supply:null,blocked_ratio:counts.supply?(counts.held+counts.confirmed)/counts.supply:null})
const c1=c('standard_twin',row(1,0,1,0)),c2=c('standard_double',row(1,0,0,1)),c3=c('comfort',row(0,1,0,0)),c4=c('family',row(1,0,0,0))
const totals={counts:row(3,1,1,1),confirmed_ratio:.2,blocked_ratio:.4}
const known={...unknown,...totals,status:'known',source:'local_demo',checked_at:'2026-12-26T12:00:00+00:00',horizon:{start:'2026-12-26',end:'2027-06-20'},days:[{date:p.arrival,...totals}],categories:[c1,c2,c3,c4]}

describe('room-night evidence',()=>{
 it('allows valid or explicitly unknown data, never uses missing zero',()=>{
  expect(safeRoomNights(known,p)).toBe(true);expect(safeRoomNights(unknown,p)).toBe(true)
  expect(safeRoomNights({...unknown,counts:row(0,0,0,0)},p)).toBe(false)
 })
 it('rejects wrong date, incomplete totals, fabricated revenue, or mismatching categories',()=>{
  expect(safeRoomNights({...known,departure:'2027-01-03'},p)).toBe(false)
  expect(safeRoomNights({...known,counts:row(4,1,1,1)},p)).toBe(false)
  expect(safeRoomNights({...known,revenue:10099},p)).toBe(false)
  expect(safeRoomNights({...known,categories:[c1,c1,c3,c4]},p)).toBe(false)
  expect(safeRoomNights({...known,days:[]},p)).toBe(false)
 })
 it('rejects contradictory or unverified ratio and source',()=>{
  expect(safeRoomNights({...known,blocked_ratio:.9},p)).toBe(false)
  expect(safeRoomNights({...known,confirmed_ratio:'0.2'},p)).toBe(false)
  expect(safeRoomNights({...known,horizon:{start:'2027-01-02',end:'2027-06-20'}},p)).toBe(false)
  expect(safeRoomNights({...known,source:'pms_snapshot'},p)).toBe(false)
 })
 it('limits selection to1–30 nights and excludes checkout',()=>{
  expect(validPeriod(p)).toBe(true)
  expect(validPeriod({...p,departure:p.arrival})).toBe(false)
  expect(validPeriod({...p,departure:'2027-02-01'})).toBe(false)
 })
})
