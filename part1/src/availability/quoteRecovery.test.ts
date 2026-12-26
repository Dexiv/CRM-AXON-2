import {describe,it,expect} from 'vitest'
import {allowsAccept,allowsQuote,checkedCapacity,immediateAlternatives,matchingPreview,quoteDraft,readOnlyQuery,regularRates,scopedFacts,verifiedPolicy} from './quoteRecovery'
import type {HotelFacts,QuoteResponse} from './quoteRecovery'
import type {Preview,Quote,Rate} from './rules'
const dates={check_in:'2026-12-29',check_out:'2027-01-02'}
const facts:HotelFacts={category:'Double',adults:4,rooms:1,children_ages:'none',...dates}
const now=Date.parse('2026-12-26T12:00:00Z'),checked='2026-12-26T12:00:00Z'
const wrong:QuoteResponse={reason:'capacity_mismatch',capacity_max:2,requested_category:'standard_double',guests:4,package_source:'local_demo',package_policy:'mandatory',rate_preference:'standard',same_stay_alternatives:[{code:'family',label:'Family',capacity:4,available_units:1,arrival:dates.check_in,departure:dates.check_out,guests:4,source:'local_demo',checked_at:checked}]}
const rate:Rate={rate_id:'verified-standard',rate_kind:'standard',total:'20000.00',currency:'KGS',basis:'nightly',nightly_amount:'5000.00',night_count:4,campaign:null}
const quote:Quote={category:'standard_double',status:'priced',reason:'priced',source:'local_demo',currency:'KGS',nights:4,options:[rate],profile_version:1,checked_at:checked,valid_until:'2026-12-26T12:05:00Z'}
const correct:HotelFacts={...facts,adults:2}
const p:Preview={decision:'available',reply:'demo',source:'local_demo',checked_at:checked,missing:[],details:{arrival:dates.check_in,departure:dates.check_out,guests:2,category:'standard_double',adults_only:true,nearby:false,categories:[{code:'standard_double',label:'Double',capacity:2,available_units:1}],quotes:[quote],price_scope:'local_demo',package_policy:'optional',package_source:'local_demo'}}
describe('same-stay quote recovery',()=>{
 it('local room-only preference blocks generic calculation and stale/package accept',()=>{
  const offer={id:'package-1',total:'100',currency:'KGS',expires_at:'2026-12-30T00:00:00Z'}
  expect(allowsQuote('any')).toBe(true);expect(allowsQuote('standard')).toBe(false);expect(allowsQuote('standard','selected-verified-regular-id')).toBe(true)
  expect(allowsAccept('standard',offer,undefined)).toBe(false);expect(allowsAccept('standard',offer,'other-offer')).toBe(false)
  expect(allowsAccept('standard',offer,'package-1')).toBe(true);expect(allowsAccept('any',offer,undefined)).toBe(true)
 })
 it('never infers a real package policy or room capacity from the demo',()=>{expect(verifiedPolicy(wrong,true)).toBe('mandatory');expect(verifiedPolicy(wrong,false)).toBe('unknown');expect(verifiedPolicy({...wrong,package_source:'none'},true)).toBe('unknown');expect(checkedCapacity(wrong,true,facts)).toBe(2);expect(checkedCapacity(wrong,false,facts)).toBeNull();expect(checkedCapacity({...wrong,guests:2},true,facts)).toBeNull()})
 it('verified alternative keeps the exact dates and all four adults, with no rate',()=>{expect(immediateAlternatives(wrong,facts,true)).toEqual([{kind:'category',category:'family',label:'Family',arrival:dates.check_in,departure:dates.check_out,guests:4,available_units:1,source:'local_demo',checked_at:checked}]);expect(immediateAlternatives(wrong,facts,false)).toEqual([]);const row=wrong.same_stay_alternatives![0];expect(immediateAlternatives({...wrong,same_stay_alternatives:[{...row,capacity:2},{...row,arrival:'2026-12-30'},{...row,guests:2},{...row,available_units:0}]},facts,true)).toEqual([])})
 it('typed same-stay standard request is read only and requires known composition',()=>{expect(scopedFacts(facts)).toEqual(facts);expect(readOnlyQuery(facts,'standard')).toEqual({arrival:dates.check_in,departure:dates.check_out,guests:4,category:'standard_double',adults_only:true,nearby:false,rate_preference:'standard'});expect(readOnlyQuery({...facts,children_ages:'6'},'standard')).toBeNull();expect(readOnlyQuery({...facts,adults:12},'any')).toBeNull()})
 it('only selectable verified regular rate, not inferred nightly package',()=>{expect(matchingPreview(p,correct)).toBe(true);expect(regularRates(p,correct,true,now)).toEqual([rate]);expect(regularRates(p,facts,true,now)).toEqual([]);expect(regularRates(p,correct,false,now)).toEqual([]);expect(regularRates(p,correct,true,now+300000)).toEqual([]);expect(regularRates({...p,details:{...p.details!,package_policy:'mandatory'}},correct,true,now)).toEqual([]);expect(regularRates({...p,details:{...p.details!,quotes:[{...quote,options:[{...rate,rate_kind:'package'}]}]}},correct,true,now)).toEqual([])})
 it('draft retains exact dates, room and adult count in all languages; reset is explicit',()=>{for(const l of ['ru','ky','en'] as const){const text=quoteDraft(facts,l,'standard');for(const fact of [dates.check_in,dates.check_out,'Double','4'])expect(text).toContain(fact)}expect(quoteDraft(facts,'ru','standard')).toContain('без пакета');expect(quoteDraft(facts,'ru','reset')).toContain('любой тариф');expect(quoteDraft(facts,'ru','any')).not.toContain('любой тариф')})
})

