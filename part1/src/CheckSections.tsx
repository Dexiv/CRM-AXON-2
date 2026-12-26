import {t as uiText} from './i18n/locale'
import {useState, useEffect} from 'react'
import {explain} from './api'
import type {Comparison, Field, Graph, Result, Role, Scenario, ScenarioSet, Trace} from './api'
import {labels, roles, title} from './shared'

const EXPECT = {get success(){return uiText("Должна дойти до завершения")}, get blocked(){return uiText("Завершение должно быть закрыто")}}

function Route({trace, g}: {trace?: Trace, g: Graph | null}) {
  if (!trace?.enabled || !g) return <small>{uiText("Нет сравнимого графа")}</small>
  return <span>{trace.path ? trace.path.map(k => title(g, k)).join(' → ') : uiText("Завершение недоступно")}</span>
}

export function FactInput({f, value, onChange}: {f: Field, value: string | number | boolean | undefined, onChange: (v: string | number | boolean | undefined) => void}) {
  const label = f.title
  if (f.type === 'choice') return <label>{label}<select value={value === undefined ? '' : String(value)}
    onChange={e => onChange(e.target.value || undefined)}><option value="">{uiText("не указано")}</option>
    {f.values!.map(v => <option key={v} value={v}>{v}</option>)}</select></label>
  if (f.type === 'boolean') return <label>{label}<select value={value === undefined ? '' : String(value)}
    onChange={e => onChange(e.target.value === '' ? undefined : e.target.value === 'true')}>
    <option value="">{uiText("не указано")}</option><option value="true">{uiText("Да")}</option><option value="false">{uiText("Нет")}</option></select></label>
  if (f.type === 'number') return <label>{label}<input type="number" value={value === undefined ? '' : String(value)}
    onChange={e => onChange(e.target.value === '' ? undefined : Math.trunc(+e.target.value))}/></label>
  return <label>{label}<input type={f.type === 'date' ? 'date' : 'text'} value={value === undefined ? '' : String(value)}
    onChange={e => onChange(e.target.value || undefined)}/></label>
}

/** The administrator's required scenarios: fixed states with the outcome that must hold. */
export function ScenariosPanel({set, fields, run, save, onEdited}: {set: ScenarioSet, fields: Field[], run: (job: () => Promise<void>) => void,
  save: (s: Scenario[]) => Promise<void>, onEdited: (edited: boolean) => void}) {
  const [items, setItems] = useState<Scenario[]>(set.scenarios)
  const [edited, setEdited] = useState(false)
  const put = (next: Scenario[]) => { setItems(next); setEdited(true) }
  useEffect(() => { onEdited(edited) }, [edited])
  const patch = (i: number, p: Partial<Scenario>) => put(items.map((s, j) => i === j ? {...s, ...p} : s))
  function fact(i: number, id: string, v: string | number | boolean | undefined) {
    const facts = {...items[i].facts}
    if (v === undefined) delete facts[id]; else facts[id] = v
    patch(i, {facts})
  }
  function add() {
    const names = new Set(items.map(s => s.name))
    let n = items.length + 1
    while (names.has(uiText("Сценарий ") + n)) n++
    put([...items, {...items[0], name: uiText("Сценарий ") + n, required: false}])
  }
  return <details open={!set.confirmed}><summary>{uiText("Обязательные сценарии · ")}{items.length}{uiText(" · версия ")}{set.version || uiText("не согласована")}</summary>
    {!set.confirmed && <p className="bad">{uiText("Набор ещё не согласован: используется стандартный. Проверьте его и подтвердите — без этого публикация закрыта.")}</p>}
    <p>{uiText("Сценарий — заявка в фиксированном состоянии и исход, который должен сохраниться. Потеря обязательного сценария блокирует публикацию; любое другое изменение поведения потребует обоснования.")}</p>
    {items.map((s, i) => <section className="group" key={i} aria-label={uiText("Сценарий ") + s.name}>
      <div className="row">
        <label>{uiText("Название")}<input value={s.name} maxLength={80} onChange={e => patch(i, {name: e.target.value})}/></label>
        <label>{uiText("Роль")}<select value={s.role} onChange={e => patch(i, {role: e.target.value as Role})}>
          <option value="employee">{roles.employee}</option><option value="admin">{roles.admin}</option></select></label>
        <label>{uiText("Ожидание")}<select value={s.expect} onChange={e => patch(i, {expect: e.target.value as Scenario['expect']})}>
          <option value="success">{EXPECT.success}</option><option value="blocked">{EXPECT.blocked}</option></select></label>
      </div>
      <div className="row">
        <label className="inline"><input type="checkbox" checked={s.submitted} onChange={e => patch(i, {submitted: e.target.checked})}/>{uiText("Гость подтвердил заявку")}</label>
        <label className="inline"><input type="checkbox" checked={s.pending} onChange={e => patch(i, {pending: e.target.checked})}/>{uiText("Сообщение в обработке")}</label>
        <label className="inline"><input type="checkbox" checked={s.unresolved} onChange={e => patch(i, {unresolved: e.target.checked})}/>{uiText("Операция не сверена")}</label>
        <label className="inline"><input type="checkbox" checked={s.required} onChange={e => patch(i, {required: e.target.checked})}/>{uiText("Обязательный")}</label>
      </div>
      <div className="row">{fields.map(f => <FactInput key={f.id} f={f} value={s.facts[f.id]} onChange={v => fact(i, f.id, v)}/>)}</div>
      <button type="button" disabled={items.length <= 1} onClick={() => put(items.filter((_, j) => j !== i))}>{uiText("Удалить сценарий")}</button>
    </section>)}
    <div className="row">
      <button type="button" disabled={items.length >= 64} onClick={add}>{uiText("Добавить сценарий")}</button>
      <button type="button" className="primary" disabled={set.confirmed && !edited} onClick={() => run(async () => { await save(items); setEdited(false) })}>
        {set.confirmed ? uiText("Сохранить набор") : uiText("Подтвердить набор")}</button>
    </div>
  </details>
}

export function CheckResults({result, g, onRule}: {result: Comparison, g: Graph, onRule: (from: string, to: string, reason: string) => void}) {
  return <>
    <p>{uiText("Действует v")}{result.active}{uiText(" → черновик № ")}{result.revision}{uiText(" · набор сценариев ")}{result.version ? uiText("версия ") + result.version : uiText("стандартный")}.</p>
    {result.failures.length > 0 && <p className="bad" role="alert">{uiText("Нарушены обязательные сценарии: ")}{result.failures.join(', ')}.</p>}
    <small>{uiText("Совпадение на этих сценариях не доказывает, что процессы ведут себя одинаково во всех состояниях заявки.")}</small>
    {result.warnings.length > 0 && <p role="note">{uiText("Изменилось поведение: ")}{result.warnings.join(', ')}{uiText(". При публикации понадобится обоснование.")}</p>}
    {result.results.map((item: Result) => <section className="check" key={item.name}>
      <div className="spread"><strong>{item.name}{item.required ? uiText(" · обязательный") : ''}</strong>
        <b className={item.ok ? 'ok' : 'bad'}>{labels[item.status]}</b></div>
      <small>{EXPECT[item.expect]}</small>
      <small>{uiText("Сейчас · ")}<Route trace={item.before} g={result.previous}/></small>
      <small>{uiText("Черновик · ")}<Route trace={item.after} g={g}/></small>
      {item.after?.enabled && item.after.structural === false && <small className="bad">{uiText("В черновике нет ни одного пути к завершению: даже без учёта ролей и условий из начального этапа не дойти до завершающего.")}</small>}
      {item.links && (item.links.added.length > 0 || item.links.removed.length > 0) && <small>
        {item.links.added.length > 0 && uiText("Открылись: ") + item.links.added.map(([a, b]) => title(g, a) + ' → ' + title(g, b)).join(', ') + '. '}
        {item.links.removed.length > 0 && uiText("Закрылись: ") + item.links.removed.map(([a, b]) => title(result.previous ?? g, a) + ' → ' + title(result.previous ?? g, b)).join(', ') + '.'}
      </small>}
      {!item.ok && item.after?.stops.map(b => <button type="button" key={b.from + b.to} className="rule" onClick={() => onRule(b.from, b.to, b.reason)}>
        {title(g, b.from)} → {title(g, b.to)} · {explain[b.reason]}{uiText(" Изменить")}</button>)}
    </section>)}
  </>
}
