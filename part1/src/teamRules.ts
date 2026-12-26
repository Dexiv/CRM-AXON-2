import {t as uiText} from './i18n/locale'
/** E04: pure helpers of the team page. The server checks every change; the page only offers it. */
import type {Role} from './api'

export type TeamMember = {id: string, name: string, role: Role, enabled: boolean, active: boolean, me: boolean}
export type TeamAction = {action: 'enable' | 'disable' | 'role', role?: Role, label: string}

export function memberState(m: TeamMember) {
  if (!m.active) return uiText("Учётная запись заблокирована")
  return m.enabled ? uiText("Активен") : uiText("Отключён")
}

export function actionsFor(m: TeamMember): TeamAction[] {
  const state: TeamAction = m.enabled ? {action: 'disable', label: uiText("Отключить")} : {action: 'enable', label: uiText("Включить")}
  const role: TeamAction = m.role === 'admin' ? {action: 'role', role: 'employee', label: uiText("Сделать сотрудником")}
    : {action: 'role', role: 'admin', label: uiText("Сделать администратором")}
  return [state, role]
}

const LOGIN = /^[A-Za-z0-9_.@+-]{1,150}$/

/** The operator command that adds a member (the web role cannot write the membership registry). */
export function inviteCommand(org: string, login: string, role: Role) {
  if (!LOGIN.test(login)||!/^[-a-z0-9]+$/.test(org)||!['admin','employee'].includes(role)) return null
  // The operator supplies TEAM_PASSWORD separately in the protected server environment.
  return 'python team_admin.py --org '+org+' invite '+login+' '+role
}

export function safeTeamCommand(command:string){
 return /^python team_admin\.py --org [-a-z0-9]+ (?:(?:enable|disable) [A-Za-z0-9_.@+-]{1,150}|(?:role|invite) [A-Za-z0-9_.@+-]{1,150} (?:admin|employee))$/.test(command)
}
export function teamMembersValid(members:TeamMember[],admins:number){
 if(!Array.isArray(members)||!Number.isSafeInteger(admins)||admins<0)return false
 const ids=new Set<string>()
 return members.every(m=>{if(!m||typeof m.id!=='string'||!m.id||ids.has(m.id)||typeof m.name!=='string'||!['admin','employee'].includes(m.role)||![m.enabled,m.active,m.me].every(v=>typeof v==='boolean'))return false;ids.add(m.id);return true})&&members.filter(m=>m.role==='admin'&&m.enabled&&m.active).length===admins
}
