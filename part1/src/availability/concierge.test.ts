import {describe,it,expect} from 'vitest'
import {tr,localizedCount,example,locales} from './locale'
import type {Locale} from './locale'
import {quoteRates,validAlternatives} from './Results'
import type {Alternative,Quote,Rate,Stay,Preview} from './rules'
import {safePreview,lookupParams,stayIssue} from './rules'
const s:Stay={arrival:'2027-01-04',departure:'2027-01-07',guests:'2'}
const now=Date.parse('2027-01-01T10:00:00Z')
const stamp='2027-01-01T10:00:00Z'
const r:Rate={rate_id:'demo',total:'15000.00',currency:'KGS',basis:'nightly',nightly_amount:'5000.00',night_count:3,campaign:null}
const q:Quote={category:'standard_twin',status:'priced',reason:'priced',source:'local_demo',currency:'KGS',nights:3,options:[r],profile_version:1,checked_at:stamp,valid_until:'2027-01-01T10:05:00Z'}
const a:Alternative={kind:'category',category:'standard_twin',label:'Standard Twin',arrival:s.arrival,departure:s.departure,guests:2,available_units:1,source:'local_demo',checked_at:stamp,quote:q}
describe('read-only concierge rollout',()=>{
 it('all supported UI languages include explicit date/quote/handoff labels',()=>{for(const l of Object.keys(locales) as Locale[]){expect(tr(l,'allAdults')).not.toBe('');expect(tr(l,'total')).not.toBe(tr(l,'perNight'));expect(tr(l,'contactScope')).not.toBe('');expect(example(l,s.arrival,s.departure)).toContain(s.arrival);expect(stayIssue({...s,guests:'0'},'2027-01-01',l)?.message).toBe(tr(l,'invalidGuests'))}expect(localizedCount('ru',3,'night')).toBe('3 ночи');expect(localizedCount('ky',3,'night')).toBe('3 түн');expect(localizedCount('en',1,'night')).toBe('1 night')})
 it('preserves legacy params and includes option flags only when explicit',()=>{expect(lookupParams(s)).not.toContain('options');expect(lookupParams(s,{adultsOnly:false,nearby:false})).toContain('options=1');expect(lookupParams(s,{adultsOnly:true,nearby:true})).toContain('adults_only=1&nearby=1')})
 it('price needs adult consent, demo source, valid period and unexpired quote',()=>{expect(quoteRates(q,true,'local_demo',3,now)).toEqual([r]);expect(quoteRates(q,false,'local_demo',3,now)).toEqual([]);expect(quoteRates(q,true,'pms_snapshot',3,now)).toEqual([]);expect(quoteRates(q,true,'local_demo',4,now)).toEqual([]);expect(quoteRates(q,true,'local_demo',3,now+300000)).toEqual([])})
 it('does not treat an incorrect total as a nightly rate or arbitrarily divide a package',()=>{expect(quoteRates({...q,options:[{...r,total:'7000.00'}]},true,'local_demo',3,now)).toEqual([]);expect(quoteRates({...q,options:[{...r,currency:'USD' as 'KGS'}]},true,'local_demo',3,now)).toEqual([]);expect(quoteRates({...q,options:[{...r,total:'9000.00',basis:'package',nightly_amount:null}]},true,'local_demo',3,now)).toHaveLength(1)})
 it('alternative must match source/guest count/duration, nearby dates require consent, options deduplicated',()=>{const shift={...a,kind:'dates' as const,arrival:'2027-01-05',departure:'2027-01-08'};expect(validAlternatives([a,a,shift],s,'local_demo',false)).toEqual([a]);expect(validAlternatives([a,shift],s,'local_demo',true)).toEqual([a,shift]);expect(validAlternatives([{...a,guests:3},{...a,departure:'2027-01-08'},{...a,source:'pms_snapshot'},{...a,available_units:0}],s,'local_demo',true)).toEqual([])})
 it('a reviewed fact answer is not inventory evidence',()=>{expect(safePreview({decision:'information',source:'reviewed_faq',reply:'check-in 16:00'} as Preview)).toBe(true);expect(safePreview({decision:'available',source:'reviewed_faq',reply:'available'} as Preview)).toBe(false);expect(safePreview({decision:'information',source:'none',reply:'not reviewed'} as Preview)).toBe(false)})
})

