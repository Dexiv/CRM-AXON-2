import {describe, it, expect} from 'vitest'
import {inviteCommand, memberState, actionsFor, safeTeamCommand, teamMembersValid} from './teamRules'

const admin = {id: 'a', name: 'demo', role: 'admin' as const, enabled: true, active: true, me: true}
const employee = {id: 'b', name: 'employee_b', role: 'employee' as const, enabled: true, active: true, me: false}

describe('memberState', () => {
  it('labels the state in words, not only by colour', () => {
    expect(memberState(employee)).toBe('Активен')
    expect(memberState({...employee, enabled: false})).toBe('Отключён')
    expect(memberState({...employee, active: false})).toBe('Учётная запись заблокирована')
  })
})

describe('actionsFor', () => {
  it('offers the opposite state and the other role', () => {
    expect(actionsFor(employee)).toEqual([{action: 'disable', label: 'Отключить'}, {action: 'role', role: 'admin', label: 'Сделать администратором'}])
    expect(actionsFor({...admin, enabled: false})).toEqual([{action: 'enable', label: 'Включить'}, {action: 'role', role: 'employee', label: 'Сделать сотрудником'}])
  })
})

describe('inviteCommand', () => {
  it('builds the operator command for a valid login and role', () => {
    expect(inviteCommand('nomad-lab', 'new_staff', 'employee')).toBe('python team_admin.py --org nomad-lab invite new_staff employee')
  })

  it('refuses a login the command would refuse', () => {
    expect(inviteCommand('nomad-lab', 'имя пользователя', 'employee')).toBeNull()
    expect(inviteCommand('nomad-lab', '', 'admin')).toBeNull()
  })
})

it('copyable preflight commands contain no password or shell injection',()=>{
 expect(safeTeamCommand('python team_admin.py --org nomad-lab invite new_staff employee')).toBe(true)
 expect(safeTeamCommand('python team_admin.py --org nomad-lab disable demo; dir')).toBe(false)
 expect(inviteCommand('nomad-lab;echo','new_staff','employee')).toBeNull()
 expect(inviteCommand('nomad-lab','new_staff','employee')).not.toContain('TEAM_PASSWORD')
})
it('validates the server membership count and refuses fake empty or duplicate membership rows',()=>{
 expect(teamMembersValid([admin,employee],1)).toBe(true)
 expect(teamMembersValid([admin,employee],0)).toBe(false)
 expect(teamMembersValid([admin,admin],2)).toBe(false)
})
