import {useState, useRef, useEffect} from 'react'
import {focusSoon} from './focus'
import {api, ApiError, root} from './api'
import type {Role} from './api'
import {roles} from './shared'
import type {Run} from './shared'
import {actionsFor, inviteCommand, memberState} from './teamRules'
import type {TeamAction, TeamMember} from './teamRules'

type Outcome = {member: string, error?: string, command?: string}

/** E04: the team of the organization for the administrator. The page checks a change; the operator applies it. */
export function Team({org, run, fetch}: {org: string, run: Run, fetch: Run}) {
  const [members, setMembers] = useState<TeamMember[]>([])
  const [admins, setAdmins] = useState(0)
  const [outcome, setOutcome] = useState<Outcome>()
  const [login, setLogin] = useState('')
  const [role, setRole] = useState<Role>('employee')
  const opener = useRef<HTMLButtonElement | null>(null)
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => { fetch(async () => { const r = await api<{members: TeamMember[], active_admins: number}>(root + '/part1/members'); setMembers(r.members); setAdmins(r.active_admins) }) }, [])
  useEffect(() => { if (outcome) focusSoon(() => panel.current) }, [outcome])
  async function check(m: TeamMember, a: TeamAction) {
    try {
      const r = await api<{command: string}>(root + '/part1/members/check', {member: m.id, action: a.action, ...(a.role ? {role: a.role} : {})})
      setOutcome({member: m.id, command: r.command})
    } catch (e) {
      if (e instanceof ApiError && e.code !== 'denied' && e.code !== 'not_found') { setOutcome({member: m.id, error: e.message}); return }
      throw e
    }
  }
  function close() { setOutcome(undefined); focusSoon(() => opener.current) }
  const invite = inviteCommand(org, login.trim(), role)
  return <section className="stack" aria-label="Команда">
    <h1>Команда</h1>
    <p>Активных администраторов: {admins}. Организация не может остаться без активного администратора — это правило проверяет сервер.</p>
    <p>Веб-приложение работает под ролью базы данных, которой разрешено только читать реестр участников. Изменение применяет
      оператор сервера командой <code>team_admin.py</code>: она проверяет то же правило под блокировкой и записывает журнал.</p>
    <div className="panel">{members.map(m => <div key={m.id} className="stack-tight">
      <div className="line"><div><b>{m.name}{m.me ? ' · вы' : ''}</b><small>{roles[m.role]} · {memberState(m)}</small></div>
        <div className="row">{actionsFor(m).map(a => <button key={a.label} aria-label={a.label + ': ' + m.name}
          onClick={e => { opener.current = e.currentTarget; run(() => check(m, a)) }}>{a.label}</button>)}</div></div>
      {outcome?.member === m.id && <div ref={panel} tabIndex={-1} className="confirm" role={outcome.error ? 'alert' : 'status'}
        aria-label="Результат проверки изменения" onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); close() } }}>
        {outcome.error ? <b className="bad">{outcome.error}</b> : <>
          <b>Изменение допустимо. Выполните на сервере:</b><code>{outcome.command}</code></>}
        <button type="button" onClick={close}>Закрыть</button></div>}</div>)}</div>
    <form className="panel" aria-label="Пригласить участника" onSubmit={e => e.preventDefault()}>
      <h2>Пригласить участника</h2>
      <div className="row"><label>Учётная запись<input value={login} maxLength={150} spellCheck={false} onChange={e => setLogin(e.target.value)}/></label>
        <label>Роль<select value={role} onChange={e => setRole(e.target.value as Role)}>
          <option value="employee">Сотрудник</option><option value="admin">Администратор</option></select></label></div>
      {login.trim() && (invite ? <><small>Команда оператора (пароль задаётся на сервере и не проходит через страницу):</small><code>{invite}</code></>
        : <small className="bad">Учётная запись: латинские буквы, цифры и знаки _ . @ + -, до 150 символов.</small>)}
    </form>
  </section>
}
