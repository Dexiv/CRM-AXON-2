import {t as uiText} from './i18n/locale'
import {useState} from 'react'
import type {KeyboardEvent} from 'react'
import type {Edge, Field, Graph, Profile, Role} from './api'
import {
  addStage, addTransition, deleteStage, deleteTransition, kindRemovals, locks, moveStage, renameStage,
  setInitial, setKind, stageRemovals, targets, updateTransition,
} from './graph'
import type {Explained, Kind} from './graph'
import {roles, title} from './shared'

export type Marks = {stages: Set<string>, edges: Set<string>}
export type SectionProps = {g: Graph, onChange: (g: Graph) => void, issue: Explained | null, marks: Marks}

const KINDS: Record<Kind, string> = {get open(){return uiText("Рабочий")}, get completed(){return uiText("Завершение")}, get lost(){return uiText("Отказ")}}
const edgeKey = (e: Edge): string => e.from + '>' + e.to
const arrow = (g: Graph, e: Edge): string => title(g, e.from) + ' → ' + title(g, e.to)

function Changed({on}: {on: boolean}) {
  return on ? <small className="tag">{uiText("изменено")}</small> : null
}

function Issue({text}: {text?: string}) {
  return text ? <small className="bad" role="alert">{text}</small> : null
}

function escape(close: () => void) {
  return (e: KeyboardEvent) => { if (e.key === 'Escape') close() }
}

export function StagesSection({g, onChange, issue, marks}: SectionProps) {
  const [pending, setPending] = useState<{id: string, kind?: Kind} | null>(null)
  const [name, setName] = useState('')
  const flagged = (id: string): boolean => issue?.stage === id || !!issue?.stages?.includes(id)
  function requestKind(id: string, kind: Kind) {
    if (kindRemovals(g, id, kind).length) setPending({id, kind})
    else onChange(setKind(g, id, kind))
  }
  function confirm() {
    if (!pending) return
    onChange(pending.kind ? setKind(g, pending.id, pending.kind) : deleteStage(g, pending.id))
    setPending(null)
  }
  return <>
    <p>{uiText("Этапы — колонки воронки. Начальный этап получает каждую новую заявку. Порядок колонок на начальный этап не влияет.")}</p>
    {g.stages.map((s, i) => {
      const removals = pending?.id === s.id
        ? (pending.kind ? kindRemovals(g, s.id, pending.kind) : stageRemovals(g, s.id)) : []
      return <div key={s.id}>
        <div id={'stage-' + s.id} className={'line' + (marks.stages.has(s.id) ? ' changed' : '') + (flagged(s.id) ? ' issue' : '')}>
          <label>{uiText("Название этапа ")}{i + 1}
            <input value={s.title} maxLength={80} onChange={e => onChange(renameStage(g, s.id, e.target.value))}/></label>
          <label>{uiText("Тип")}<select value={s.kind} disabled={s.id === g.initial} aria-label={uiText("Тип этапа ") + s.title}
              onChange={e => requestKind(s.id, e.target.value as Kind)}>
              {(Object.keys(KINDS) as Kind[]).map(k => <option key={k} value={k}>{KINDS[k]}</option>)}
            </select></label>
          <label className="inline"><input type="radio" name="initial" checked={g.initial === s.id}
            disabled={s.kind !== 'open'} onChange={() => onChange(setInitial(g, s.id))}/>{uiText(" Начальный")}</label>
          <div className="row">
            <button type="button" aria-label={uiText("Выше: ") + s.title} disabled={i === 0}
              onClick={() => onChange(moveStage(g, s.id, -1))}>↑</button>
            <button type="button" aria-label={uiText("Ниже: ") + s.title} disabled={i === g.stages.length - 1}
              onClick={() => onChange(moveStage(g, s.id, 1))}>↓</button>
            <button type="button" disabled={s.id === g.initial}
              title={s.id === g.initial ? uiText("Сначала назначьте начальным другой этап") : undefined}
              onClick={() => setPending({id: s.id})}>{uiText("Удалить")}</button>
          </div>
          <Changed on={marks.stages.has(s.id)}/>
          {flagged(s.id) && <Issue text={issue?.text}/>}
        </div>
        {pending?.id === s.id && <div className="confirm" role="alertdialog" aria-label={uiText("Подтверждение")} onKeyDown={escape(() => setPending(null))}>
          <b>{pending.kind ? uiText("Сделать этап «") + s.title + uiText("» типом «") + KINDS[pending.kind] + '»?' : uiText("Удалить этап «") + s.title + '»?'}</b>
          {removals.length ? <><small>{uiText("Вместе с ним будут удалены переходы:")}</small>
            <ul>{removals.map(e => <li key={edgeKey(e)}>{arrow(g, e)}</li>)}</ul></>
            : <small>{uiText("Ни один переход не затронут.")}</small>}
          <small>{uiText("Заявки старых версий это не изменит: у разговора остаётся его версия.")}</small>
          <div className="row"><button type="button" className="primary" autoFocus onClick={confirm}>
            {pending.kind ? uiText("Сменить тип") : uiText("Удалить этап")}</button>
            <button type="button" onClick={() => setPending(null)}>{uiText("Отмена")}</button></div>
        </div>}
      </div>
    })}
    <form className="row" onSubmit={e => { e.preventDefault(); if (name.trim()) { onChange(addStage(g, name.trim())); setName('') } }}>
      <label>{uiText("Новый этап")}<input value={name} maxLength={80} onChange={e => setName(e.target.value)} placeholder={uiText("Например, Проверка оплаты")}/></label>
      <button disabled={!name.trim() || g.stages.length >= 32}>{uiText("Добавить этап")}</button>
    </form>
  </>
}

function Condition({g, e, i, fields, onChange}: {g: Graph, e: Edge, i: number, fields: Field[], onChange: (g: Graph) => void}) {
  const testable = fields.filter(f => f.type === 'boolean' || (f.type === 'choice' && f.values?.length))
  const field = testable.find(f => f.id === e.when?.field)
  function pick(id: string) {
    const f = testable.find(x => x.id === id)
    onChange(updateTransition(g, i, {when: f ? {field: f.id, equals: f.type === 'boolean' ? true : f.values![0]} : undefined}))
  }
  if (!testable.length) return null
  return <div className="row">
    <label>{uiText("Условие")}<select value={e.when?.field ?? ''} aria-label={uiText("Условие перехода ") + arrow(g, e)} onChange={ev => pick(ev.target.value)}>
      <option value="">{uiText("Без условия")}</option>
      {testable.map(f => <option key={f.id} value={f.id}>{f.title}</option>)}</select></label>
    {field && <label>{uiText("Значение")}<select aria-label={uiText("Значение условия ") + arrow(g, e)}
      value={String(e.when!.equals)}
      onChange={ev => onChange(updateTransition(g, i, {when: {field: field.id, equals: field.type === 'boolean' ? ev.target.value === 'true' : ev.target.value}}))}>
      {field.type === 'boolean' ? <><option value="true">{uiText("Да")}</option><option value="false">{uiText("Нет")}</option></>
        : field.values!.map(v => <option key={v} value={v}>{v}</option>)}</select></label>}
  </div>
}

export function TransitionsSection({g, onChange, issue, marks, fields}: SectionProps & {fields: Field[]}) {
  const [choice, setChoice] = useState<Record<string, string>>({})
  return <>
    <p>{uiText("Переход — разрешённое действие сотрудника. Завершение всегда требует подачи гостя, отказ — причины, возврат из завершённого этапа делает только администратор.")}</p>
    {g.stages.map(s => {
      const free = targets(g, s.id)
      const picked = free.includes(choice[s.id]) ? choice[s.id] : free[0]
      return <section className="group" key={s.id} aria-label={uiText("Переходы из ") + s.title}>
        <h3>{uiText("Из «")}{s.title}»</h3>
        {g.transitions.map((e, i) => {
          if (e.from !== s.id) return null
          const lock = locks(g, e)
          const flagged = issue?.transition === i && issue.step === 'transitions'
          return <div key={edgeKey(e)} id={'edge-' + i} className={'line' + (marks.edges.has(edgeKey(e)) ? ' changed' : '') + (flagged ? ' issue' : '')}>
            <div><strong>→ {title(g, e.to)}</strong><Changed on={marks.edges.has(edgeKey(e))}/></div>
            <label className="inline"><input type="checkbox" checked={e.evidence === 'submitted'} disabled={lock.evidence}
              onChange={ev => onChange(updateTransition(g, i, {evidence: ev.target.checked ? 'submitted' : 'none'}))}/>{uiText("Нужна подача гостя")}{lock.evidence && uiText(" (обязательно для завершения)")}</label>
            <label className="inline"><input type="checkbox" checked={e.reason_required} disabled={lock.reason}
              onChange={ev => onChange(updateTransition(g, i, {reason_required: ev.target.checked}))}/>{uiText("Указать причину")}{lock.reason && uiText(" (обязательно)")}</label>
            {fields.length > 0 && <details><summary>{uiText("Обязательные поля · ")}{e.fields.length}</summary>
              {fields.map(f => <label className="inline" key={f.id}><input type="checkbox" checked={e.fields.includes(f.id)}
                onChange={ev => onChange(updateTransition(g, i, {fields: ev.target.checked ? [...e.fields, f.id] : e.fields.filter(x => x !== f.id)}))}/>
                {f.title}</label>)}</details>}
            <Condition g={g} e={e} i={i} fields={fields} onChange={onChange}/>
            <button type="button" aria-label={uiText("Удалить переход ") + arrow(g, e)} onClick={() => onChange(deleteTransition(g, i))}>{uiText("Удалить переход")}</button>
            {flagged && <Issue text={issue?.text}/>}
          </div>
        })}
        {free.length > 0 ? <div className="row">
          <label>{uiText("Куда")}<select aria-label={uiText("Новый переход из ") + s.title} value={picked}
            onChange={e => setChoice({...choice, [s.id]: e.target.value})}>
            {free.map(id => <option key={id} value={id}>{title(g, id)}</option>)}</select></label>
          <button type="button" onClick={() => onChange(addTransition(g, s.id, picked))}>{uiText("Добавить переход")}</button>
        </div> : <small>{uiText("Все допустимые переходы из этого этапа уже есть.")}</small>}
      </section>
    })}
  </>
}

export function RightsSection({g, onChange, issue, marks}: SectionProps) {
  return <>
    <p>{uiText("Кому разрешён каждый переход. Возврат из завершённого этапа закреплён за администратором.")}</p>
    {g.transitions.map((e, i) => {
      const lock = locks(g, e)
      const flagged = issue?.transition === i && issue.step === 'rights'
      const value = e.roles.length === 2 ? 'both' : e.roles[0]
      return <div className={'line' + (marks.edges.has(edgeKey(e)) ? ' changed' : '') + (flagged ? ' issue' : '')} key={edgeKey(e)}>
        <div><strong>{arrow(g, e)}</strong>
          <small>{[e.reason_required ? uiText("с причиной") : '', e.evidence === 'submitted' ? uiText("после подачи") : '', e.when ? uiText("с условием") : ''].filter(Boolean).join(' · ') || uiText("без дополнительных условий")}</small></div>
        <select id={'right-' + i} aria-label={uiText("Права на переход ") + arrow(g, e)} value={value} disabled={lock.roles}
          onChange={ev => onChange(updateTransition(g, i, {roles: ev.target.value === 'both' ? ['employee', 'admin'] : [ev.target.value as Role]}))}>
          <option value="both">{uiText("Обе роли")}</option><option value="admin">{roles.admin}</option><option value="employee">{roles.employee}</option>
        </select>
        {lock.roles && <small>{uiText("Только администратор: возврат из завершённого этапа")}</small>}
        <Changed on={marks.edges.has(edgeKey(e))}/>
        {flagged && <Issue text={issue?.text}/>}
      </div>
    })}
  </>
}

export function ProfileSummary({profile, code}: {profile: Profile, code: string}) {
  const p = profile.config.profile
  return <>
    <p>{uiText("Профиль определяет отрасль и способ расчёта. Его адаптер после публикации не меняется.")}</p>
    <div className="line"><div><strong>{p.title}</strong><small>{uiText("Код ")}{code}{uiText(" · схема v")}{p.schema_version}{p.adapter ? uiText(" · адаптер ") + p.adapter : ''}</small></div></div>
    <div className="line"><div><strong>{uiText("Версии")}</strong><small>{uiText("Действует v")}{profile.active}{uiText(" · всего опубликовано ")}{profile.versions.length}</small></div></div>
  </>
}
