import type {Notifications,User,Membership} from '../api'
import type {ChannelInfo} from '../channelRules'
import type {Tab} from '../shared'
import {permitted} from './navigation'

export const defaultProfile=(who:User)=>who.experiment?.code&&who.profiles.some(p=>p.code===who.experiment!.code)?who.experiment.code:who.profiles[0]?.code??''
export const defaultSection=(who:User):Tab=>who.experiment||who.role==='admin'?'process':'cases'
/** A profile is never inferred from a case identifier or an organization name. */
export function destination(who:User,current:string,tab:Tab,profile?:string):{tab:Tab;profile:string}|null{
 const code=profile??current
 if(!who.profiles.some(p=>p.code===code)||who.experiment&&code!==who.experiment.code)return null
 const next=tab==='inventory'&&code!=='hotel'?'cases':tab
 return permitted(who,code).some(e=>e.id===next)?{tab:next,profile:code}:null
}
export function currentMembership(list:Membership[],slug:string,who:User){return list.map(m=>m.slug===slug?{...m,name:who.organization,role:who.role}:m)}
export function taskSnapshot(x:Notifications):boolean{
 return !!x&&Number.isSafeInteger(x.assigned)&&x.assigned>=0&&Number.isSafeInteger(x.overdue)&&x.overdue>=0&&x.overdue<=x.assigned&&Array.isArray(x.handed)&&x.handed.length<=10&&x.handed.every(h=>h&&typeof h.chat_id==='string'&&!!h.chat_id&&Number.isInteger(h.cases)&&h.cases>=1&&(h.by===null||typeof h.by==='string')&&Number.isFinite(Date.parse(h.created_at)))
}
export type ConfigState='disabled'|'limited'|'enabled'
export function configState(c:ChannelInfo):ConfigState{return !c.enabled?'disabled':!c.verification_configured||!c.token_configured?'limited':'enabled'}
export function channelSnapshot(list:ChannelInfo[]):boolean{
 if(!Array.isArray(list))return false
 const ids=new Set<string>()
 return list.every(c=>{
  if(!c||typeof c.id!=='string'||!c.id||ids.has(c.id)||typeof c.account!=='string'||typeof c.provider!=='string'||typeof c.profile!=='string'||typeof c.callback!=='string'||![c.enabled,c.verification_configured,c.token_configured,c.review_topics,c.guest_choices].every(v=>typeof v==='boolean')||!Number.isInteger(c.collect_seconds)||c.collect_seconds<0||c.collect_seconds>5)return false
  ids.add(c.id);return true
 })
}
export function countsOf(list:ChannelInfo[]){
 return {records:list.length,enabled:list.filter(c=>c.enabled).length,missing:list.filter(c=>!c.verification_configured||!c.token_configured).length,limited:list.filter(c=>configState(c)==='limited').length}
}

