/** E04: pure helpers of the team page. The server checks every change; the page only offers it. */
import type {Role} from './api'

export type TeamMember = {id: string, name: string, role: Role, enabled: boolean, active: boolean, me: boolean}
export type TeamAction = {action: 'enable' | 'disable' | 'role', role?: Role, label: string}

export function memberState(m: TeamMember) {
  if (!m.active) return 'Учётная запись заблокирована'
  return m.enabled ? 'Активен' : 'Отключён'
}

export function actionsFor(m: TeamMember): TeamAction[] {
  const state: TeamAction = m.enabled ? {action: 'disable', label: 'Отключить'} : {action: 'enable', label: 'Включить'}
  const role: TeamAction = m.role === 'admin' ? {action: 'role', role: 'employee', label: 'Сделать сотрудником'}
    : {action: 'role', role: 'admin', label: 'Сделать администратором'}
  return [state, role]
}

const LOGIN = /^[A-Za-z0-9_.@+-]{1,150}$/

/** The operator command that adds a member (the web role cannot write the membership registry). */
export function inviteCommand(org: string, login: string, role: Role) {
  if (!LOGIN.test(login)) return null
  return `TEAM_PASSWORD=<пароль от 12 символов> python team_admin.py --org ${org} invite ${login} ${role}`
}
