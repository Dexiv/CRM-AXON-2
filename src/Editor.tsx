import {useState, useEffect} from 'react'
import {api, root, examples, explain} from './api'
import type {Check, Comparison, Config, Field, Graph, Profile, Trace} from './api'
import {diff, explainError, fixStep} from './graph'
import type {Diff, Explained, Step} from './graph'
import {labels, samples, title} from './shared'
import type {Props, Tab} from './shared'
import {ProfileSummary, RightsSection, StagesSection, TransitionsSection} from './ProcessSections'
import type {Marks} from './ProcessSections'
import {CatalogSection, FieldsSection} from './TermsSections'
import {catalogChanges, fieldChanges} from './terms'
import type {Catalog, FieldSpec} from './terms'

const STEPS = ['Профиль', 'Каталог', 'Поля', 'Этапы', 'Переходы', 'Права', 'Проверка', 'Публикация']
const EDIT_STEP: Record<Step, number> = {catalog: 1, fields: 2, stages: 3, transitions: 4, rights: 5}
const CHECK = 6, PUBLISH = 7
const FIELD_NAMES: Record<string, string> = {roles: 'права', fields: 'поля', evidence: 'подача', reason_required: 'причина', when: 'условие'}
type Mode = 'wizard' | 'direct'
type EditorProps = Props & {dirty: boolean, setDirty: (v: boolean) => void, note: (s: string) => void, go: (t: Tab) => void}

const edgeKey = (e: {from: string, to: string}): string => e.from + '>' + e.to

function marksOf(d: Diff): Marks {
  return {
    stages: new Set([...d.stagesAdded.map(s => s.id), ...d.stagesRenamed.map(s => s.id), ...d.kindsChanged.map(s => s.id)]),
    edges: new Set([...d.transitionsAdded.map(edgeKey), ...d.transitionsChanged.map(edgeKey)]),
  }
}

function Route({trace, g}: {trace?: Trace, g: Graph}) {
  if (!trace?.enabled) return <small>Нет сравнимого графа</small>
  return <span>{trace.path ? trace.path.map(k => title(g, k)).join(' → ') : 'Завершение недоступно'}</span>
}

function Changes({d, before, after}: {d: Diff, before: Graph | null, after: Graph}) {
  const arrow = (g: Graph, e: {from: string, to: string}): string => title(g, e.from) + ' → ' + title(g, e.to)
  const rows: [string, string[]][] = [
    ['Новые этапы', d.stagesAdded.map(s => s.title)],
    ['Удалённые этапы', d.stagesRemoved.map(s => s.title)],
    ['Переименованы', d.stagesRenamed.map(s => s.before + ' → ' + s.after)],
    ['Изменён тип', d.kindsChanged.map(s => title(after, s.id))],
    ['Начальный этап', d.initialChanged && before ? [title(before, d.initialChanged.before) + ' → ' + title(after, d.initialChanged.after)] : []],
    ['Порядок колонок', d.orderChanged ? ['изменён'] : []],
    ['Новые переходы', d.transitionsAdded.map(e => arrow(after, e))],
    ['Удалённые переходы', d.transitionsRemoved.map(e => arrow(before ?? after, e))],
    ['Изменённые переходы', d.transitionsChanged.map(e => arrow(after, e) + ' (' + e.fields.map(f => FIELD_NAMES[f] ?? f).join(', ') + ')')],
  ]
  return <>{rows.filter(([, items]) => items.length).map(([name, items]) =>
    <div className="check" key={name}><b>{name}</b><small>{items.join(' · ')}</small></div>)}</>
}

export function Editor({code, run, dirty, setDirty, note, go}: EditorProps) {
  const [profile, setProfile] = useState<Profile>()
  const [draft, setDraft] = useState<Config>()
  const [fields, setFields] = useState<Field[]>([])
  const [mode, setMode] = useState<Mode>('wizard')
  const [step, setStep] = useState(0)
  const [reached, setReached] = useState(0)
  const [issue, setIssue] = useState<Explained | null>(null)
  const [result, setResult] = useState<Comparison>()
  const [published, setPublished] = useState<number | null>(null)
  const url = root + '/profiles/' + code

  function accept(p: Profile) {
    setProfile(p); setDraft(p.config); setFields(p.public_fields); setDirty(false); setIssue(null); setResult(undefined)
  }
  async function load() { accept(await api<Profile>(url)) }
  // New screens mount during a navigation event after the previous command completes.
  useEffect(() => { run(load) }, [code])
  if (!profile || !draft) return <button onClick={() => run(load)}>Загрузить процесс</button>

  const current: Config = draft
  const g = current.pipeline
  const before = profile.published_config
  const changes = diff(profile.published, g)
  const marks = marksOf(changes)
  const rates = catalogChanges(before?.catalog, draft.catalog)
  const fieldDiff = fieldChanges(before?.profile.fields, draft.profile.fields)
  const changedFields = new Set([...fieldDiff.added, ...fieldDiff.changed])
  const config = draft

  function update(next: Config) {
    setDraft(next); setDirty(true); setIssue(null); setResult(undefined); setPublished(null)
    if (mode === 'wizard') setReached(r => Math.min(r, step))
  }
  const change = (pipeline: Graph) => update({...current, pipeline})
  const changeCatalog = (catalog: Catalog) => update({...current, catalog})
  const changeFields = (list: FieldSpec[]) => update({...current, profile: {...current.profile, fields: list}})
  function restorePublished() {
    if (!before) return
    update({...current, pipeline: before.pipeline, catalog: before.catalog, profile: {...current.profile, fields: before.profile.fields}})
  }
  /** Server dry run. Errors that must be fixed on a step up to `limit` stop the user. */
  async function validate(limit: number): Promise<boolean> {
    const r = await api<Check>(url, {action: 'check', revision: profile!.revision, config})
    if (r.ok) { setIssue(null); setFields(r.public_fields ?? fields); return true }
    const explained = explainError({error: r.error!, stages: r.stages ?? []}, g)
    setIssue(explained)
    // An error the editor cannot place stops every step.
    if (explained.step === null) return false
    const fix = EDIT_STEP[fixStep(r.error!)]
    if (fix > limit) return true
    if (mode === 'wizard') setStep(fix)
    return false
  }
  async function persist(): Promise<Profile> {
    const p = await api<Profile>(url, {action: 'save', revision: profile!.revision, config})
    accept(p)
    note('Черновик сохранён. Действующие правила остались прежними.')
    return p
  }
  async function compareWith(p: Profile) {
    setResult(await api<Comparison>(root + '/part1/' + code + '/compare',
      {revision: p.revision, active: p.active, examples: examples(code)}))
  }
  function advance() { const n = step + 1; setStep(n); setReached(r => Math.max(r, n)) }
  async function next() {
    if (step < EDIT_STEP.catalog) return advance()
    if (step < EDIT_STEP.rights) { if (await validate(step)) advance(); return }
    if (step === EDIT_STEP.rights) {
      if (!await validate(step)) return
      await compareWith(dirty ? await persist() : profile!)
      return advance()
    }
    advance()
  }
  async function saveDirect() { if (await validate(EDIT_STEP.rights)) await persist() }
  async function publish() {
    const p = await api<Profile>(url, {action: 'publish', revision: profile!.revision})
    accept(p); setStep(0); setReached(0); setPublished(p.active)
    note('Опубликована v' + p.active + '. Новые обращения пойдут по этим правилам, старые сохранят свою версию.')
  }
  function editRule(from: string, to: string, reason: string) {
    const index = g.transitions.findIndex(e => e.from === from && e.to === to)
    const target = reason === 'role_excluded' ? 'right-' + index : 'edge-' + index
    if (mode === 'wizard') setStep(reason === 'role_excluded' ? EDIT_STEP.rights : EDIT_STEP.transitions)
    requestAnimationFrame(() => {
      const el = document.getElementById(target)
      el?.scrollIntoView({block: 'center'})
      ;(el?.matches('select,input,button') ? el : el?.querySelector<HTMLElement>('input,select,button'))?.focus()
    })
  }

  const ready = !!result && !dirty && result.results.slice(0, 2).every(x => !!x.after?.path)
    && result.results.slice(2).every(x => !x.after?.path)
  const different = !changes.empty || rates.length > 0 || fieldDiff.added.length + fieldDiff.removed.length + fieldDiff.changed.length > 0 || fieldDiff.orderChanged
  const stuck = result ? (['employee', 'admin'] as const).filter((_, i) => !result.results[i]?.after?.path) : []
  const section = {g, onChange: change, issue, marks}

  const checkPanel = result && <>
    <p>Действует v{result.active} → черновик № {result.revision}. Первые два примера должны завершаться,
      в остальных трёх завершение должно оставаться закрытым.</p>
    {stuck.length > 0 && <p className="bad" role="alert">{stuck.map(r => r === 'employee' ? 'Сотрудник' : 'Администратор').join(' и ')} не
      может завершить заявку даже после подачи гостя.</p>}
    {result.results.map((item, i) => {
      // Stops explain a wrong outcome only; an expected block needs no fixing.
      const wrong = item.status === 'incompatible' || (i < 2 ? !item.after?.path : !!item.after?.path)
      return <section className="check" key={i}>
      <div className="spread"><strong>{samples[i]}</strong>
        <b className={wrong ? 'bad' : 'ok'}>{labels[item.status]}</b></div>
      <small>Сейчас · <Route trace={item.before} g={result.previous}/></small>
      <small>Черновик · <Route trace={item.after} g={g}/></small>
      {wrong && item.after?.stops.map(b => <button type="button" key={b.from + b.to} className="rule" onClick={() => editRule(b.from, b.to, b.reason)}>
        {title(g, b.from)} → {title(g, b.to)} · {explain[b.reason]} Изменить</button>)}
    </section>})}
    {!different ? <p>Процесс совпадает с опубликованным.</p> : !ready ? <p className="bad">Исправьте обязательные примеры перед публикацией.</p> : null}
  </>

  const publishPanel = <>
    <h2>Опубликовать v{profile.active + 1}?</h2>
    {different ? <Changes d={changes} before={profile.published} after={g}/> : <p>Изменений нет.</p>}
    {rates.length > 0 && <div className="check"><b>Изменённые тарифы</b>
      <small>{rates.map(k => draft.catalog[k].label).join(' · ')}</small>
      <small className="bad">Новые цены и остатки начнут действовать сразу, в том числе в открытых диалогах.</small></div>}
    {(fieldDiff.added.length + fieldDiff.removed.length + fieldDiff.changed.length > 0 || fieldDiff.orderChanged) &&
      <div className="check"><b>Поля</b><small>{[fieldDiff.added.length ? 'новых ' + fieldDiff.added.length : '',
        fieldDiff.removed.length ? 'удалено ' + fieldDiff.removed.length : '', fieldDiff.changed.length ? 'изменено ' + fieldDiff.changed.length : '',
        fieldDiff.orderChanged ? 'изменён порядок' : ''].filter(Boolean).join(' · ')}. Новые поля увидят только новые диалоги.</small></div>}
    <p>У старых диалогов сохранится их версия. Перед публикацией сервер ещё раз проверит ревизию и пять примеров.</p>
  </>
  const publishButton = <button className="primary" disabled={!ready || !different} onClick={() => run(publish)}>Опубликовать</button>

  const status = <p>{profile.config.profile.title} · Действует v{profile.active} · Черновик № {profile.revision} ·
    {dirty ? ' Правки не сохранены' : ' Изменения сохранены'}</p>

  return <>
    <div className="spread"><div><h1>Бизнес-процесс</h1>{status}</div>
      <div className="row" role="group" aria-label="Способ настройки">
        <button aria-pressed={mode === 'wizard'} onClick={() => setMode('wizard')}>Пошаговый мастер</button>
        <button aria-pressed={mode === 'direct'} onClick={() => setMode('direct')}>Прямой редактор</button>
      </div></div>
    <div className="row">
      <button onClick={() => { if (!dirty || confirm('Заменить свои правки сохранённым черновиком?')) run(load) }}>Загрузить сохранённый черновик</button>
      <button disabled={!before || !different} onClick={restorePublished}>Вернуть опубликованный процесс</button>
    </div>
    {published !== null && <div className="confirm"><b>Опубликована v{published}</b>
      <button className="primary" onClick={() => go('guest')}>Пробное обращение</button></div>}
    {issue && <p className="error" role="alert">Что исправить: {issue.text}</p>}

    {mode === 'wizard' ? <div className="split">
      <aside aria-label="Шаги мастера">{STEPS.map((name, i) =>
        <button key={name} aria-pressed={step === i} aria-current={step === i ? 'step' : undefined}
          disabled={i > reached} onClick={() => setStep(i)}>{i + 1}. {name}</button>)}
        <small>Изменения увидят только новые диалоги.</small></aside>
      <article className="panel">
        <h2>{STEPS[step]}</h2>
        {step === 0 && <ProfileSummary profile={profile} code={code}/>}
        {step === EDIT_STEP.catalog && <CatalogSection catalog={draft.catalog} onChange={changeCatalog} changed={new Set(rates)} issue={issue}/>}
        {step === EDIT_STEP.fields && <FieldsSection fields={draft.profile.fields} contract={profile.contract} catalog={draft.catalog}
          onChange={changeFields} changed={changedFields} issue={issue}/>}
        {step === EDIT_STEP.stages && <StagesSection {...section}/>}
        {step === EDIT_STEP.transitions && <TransitionsSection {...section} fields={fields}/>}
        {step === EDIT_STEP.rights && <RightsSection {...section}/>}
        {step === CHECK && checkPanel}
        {step === PUBLISH && publishPanel}
        <div className="row">
          {step > 0 && <button onClick={() => setStep(step - 1)}>Назад</button>}
          {step < CHECK && <button className="primary" onClick={() => run(next)}>
            {step === EDIT_STEP.rights ? 'Сохранить и проверить маршруты' : 'Далее'}</button>}
          {step === CHECK && <button className="primary" disabled={!ready || !different} onClick={advance}>К публикации</button>}
          {step === PUBLISH && publishButton}
        </div>
      </article></div>
      : <div className="split">
        <aside aria-label="Разделы">{[['catalog', 'Каталог'], ['fields', 'Поля'], ['stages', 'Этапы'], ['transitions', 'Переходы'], ['rights', 'Права'], ['check', 'Проверка'], ['publish', 'Публикация']].map(([id, name]) =>
          <button key={id} onClick={() => document.getElementById('direct-' + id)?.scrollIntoView()}>{name}</button>)}
          <small>Все разделы на одной странице. Проверка выполняется при сохранении.</small></aside>
        <div className="stack">
          <article className="panel" id="direct-catalog"><h2>Каталог</h2><CatalogSection catalog={draft.catalog} onChange={changeCatalog} changed={new Set(rates)} issue={issue}/></article>
          <article className="panel" id="direct-fields"><h2>Поля</h2><FieldsSection fields={draft.profile.fields} contract={profile.contract} catalog={draft.catalog}
            onChange={changeFields} changed={changedFields} issue={issue}/></article>
          <article className="panel" id="direct-stages"><h2>Этапы</h2><StagesSection {...section}/></article>
          <article className="panel" id="direct-transitions"><h2>Переходы</h2><TransitionsSection {...section} fields={fields}/></article>
          <article className="panel" id="direct-rights"><h2>Права</h2><RightsSection {...section}/></article>
          <article className="panel" id="direct-check"><h2>Проверка</h2>
            <div className="row"><button className={dirty ? 'primary' : ''} disabled={!dirty} onClick={() => run(saveDirect)}>Сохранить черновик</button>
              <button className={dirty ? '' : 'primary'} disabled={dirty} onClick={() => run(() => compareWith(profile))}>Проверить маршруты</button></div>
            {checkPanel}</article>
          <article className="panel" id="direct-publish">{publishPanel}<div className="row">{publishButton}</div></article>
        </div></div>}
  </>
}

