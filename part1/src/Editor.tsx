import {t as uiText,useLocale} from './i18n/locale'
import {ProcessRehearsal,processText} from './ProcessRehearsal'
import type {Example,RehearsalResult} from './rehearsalRules'
import {useState, useEffect} from 'react'
import {api, ApiError, root} from './api'
import type {Check, Comparison, Config, Field, Graph, Profile, Scenario, ScenarioSet, Versions} from './api'
import {diff, explainError, fixStep} from './graph'
import type {Diff, Explained, Step} from './graph'
import {title} from './shared'
import type {Props, Tab} from './shared'
import {ProfileSummary, RightsSection, StagesSection, TransitionsSection} from './ProcessSections'
import type {Marks} from './ProcessSections'
import {Changes} from './Changes'
import {HistoryPanel} from './HistorySection'
import {ExchangePanel} from './ExchangeSection'
import {CheckResults, ScenariosPanel} from './CheckSections'
import {CatalogSection, FieldsSection} from './TermsSections'
import {catalogChanges, fieldChanges} from './terms'
import type {Catalog, FieldSpec} from './terms'

const STEPS = ['Профиль', 'Каталог', 'Поля', 'Этапы', 'Переходы', 'Права', 'Проверка', 'Публикация']
const EDIT_STEP: Record<Step, number> = {catalog: 1, fields: 2, stages: 3, transitions: 4, rights: 5}
const CHECK = 6, PUBLISH = 7
type Mode = 'wizard' | 'direct'
type EditorProps = Props & {dirty: boolean, setDirty: (v: boolean) => void, note: (s: string) => void, go: (t: Tab) => void, locked?: Mode}

const edgeKey = (e: {from: string, to: string}): string => e.from + '>' + e.to

function marksOf(d: Diff): Marks {
  return {
    stages: new Set([...d.stagesAdded.map(s => s.id), ...d.stagesRenamed.map(s => s.id), ...d.kindsChanged.map(s => s.id)]),
    edges: new Set([...d.transitionsAdded.map(edgeKey), ...d.transitionsChanged.map(edgeKey)]),
  }
}


export function Editor({code, run, fetch = run, dirty, setDirty, note, go, locked}: EditorProps) {
  const locale=useLocale()
  const [reviewStale,setReviewStale]=useState(false)
  const [profile, setProfile] = useState<Profile>()
  const [draft, setDraft] = useState<Config>()
  const [fields, setFields] = useState<Field[]>([])
  const [mode, setMode] = useState<Mode>(locked ?? 'wizard')
  const [step, setStep] = useState(0)
  const [reached, setReached] = useState(0)
  const [issue, setIssue] = useState<Explained | null>(null)
  const [result, setResult] = useState<Comparison>()
  const [published, setPublished] = useState<number | null>(null)
  const [scenarioSet, setScenarioSet] = useState<ScenarioSet>()
  const [reason, setReason] = useState('')
  const [conflict, setConflict] = useState<Profile | null>(null)
  const [versions, setVersions] = useState<Versions>()
  const [scenarioEdits, setScenarioEdits] = useState(false)
  const url = root + '/profiles/' + code

  function accept(p: Profile) {
    setProfile(p); setDraft(p.config); setFields(p.public_fields); setDirty(false); setIssue(null); setResult(undefined)
  }
  async function load() {
    const [p, s, v] = await Promise.all([api<Profile>(url), api<ScenarioSet>(root + '/part1/' + code + '/scenarios'),
      api<Versions>(root + '/part1/' + code + '/versions')])
    accept(p); setScenarioSet(s); setVersions(v); setReviewStale(false); setScenarioEdits(false)
  }
  // New screens mount during a navigation event after the previous command completes.
  useEffect(() => { fetch(load) }, [code])
  if (!profile || !draft) return <button onClick={() => run(load)}>{uiText("Загрузить процесс")}</button>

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
  /** A stale draft keeps the user's edits on the page and asks what to do with them. */
  async function guarded<T>(job: () => Promise<T>): Promise<T | null> {
    try { return await job() } catch (e) {
      if (!(e instanceof ApiError)) throw e
      if (e.code==='stale_scenarios') {
        setReviewStale(true);setResult(undefined);return null
      }
      if (e.code!=='stale_draft') throw e
      setResult(undefined)
      setConflict(await api<Profile>(url))
      return null
    }
  }
  /** Server dry run. Errors that must be fixed on a step up to `limit` stop the user. */
  async function validate(limit: number): Promise<boolean> {
    const r = await guarded(() => api<Check>(url, {action: 'check', revision: profile!.revision, config}))
    if (r === null) return false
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
  async function persist(): Promise<Profile | null> {
    const p = await guarded(() => api<Profile>(url, {action: 'save', revision: profile!.revision, config}))
    if (p === null) return null
    accept(p)
    note(uiText("Черновик сохранён. Действующие правила остались прежними."))
    return p
  }
  async function compareWith(p: Profile, version = scenarioSet!.version) {
    const compared=await guarded(()=>api<Comparison>(root + '/part1/' + code + '/compare',{revision:p.revision,active:p.active,version}))
    if(compared===null)return false
    setResult(compared);setReviewStale(false)
    return true
  }
  async function refreshReview(){
    if(scenarioEdits&&!confirm(processText(locale,'discardScenarios')))return
    const refreshed=await api<ScenarioSet>(root+'/part1/'+code+'/scenarios')
    setScenarioSet(refreshed);setScenarioEdits(false);setResult(undefined);setReviewStale(false)
    // Do not automatically save local graph edits merely to update the scenario set.
    if(!dirty)await compareWith(profile!,refreshed.version)
  }
  async function rehearse(example:Example){
    return guarded(()=>api<RehearsalResult>(url,{action:'rehearse_process',revision:profile!.revision,config,example}))
  }
  async function saveScenarios(items: Scenario[]) {
    let s:ScenarioSet
    try{s=await api<ScenarioSet>(root+'/part1/'+code+'/scenarios',{version:scenarioSet!.version,scenarios:items})}
    catch(e){if(e instanceof ApiError&&e.code==='stale_scenarios'){setReviewStale(true);setResult(undefined)}throw e}
    setScenarioSet(s);setReviewStale(false)
    note(uiText("Набор сценариев сохранён, версия ") + s.version + '.')
    if (!dirty) await compareWith(profile!, s.version)
  }
  function advance() { const n = step + 1; setStep(n); setReached(r => Math.max(r, n)) }
  async function next() {
    if (step < EDIT_STEP.catalog) return advance()
    if (step < EDIT_STEP.rights) { if (await validate(step)) advance(); return }
    if (step === EDIT_STEP.rights) {
      if (!await validate(step)) return
      const saved = dirty ? await persist() : profile!
      if (!saved) return
      if(!await compareWith(saved))return
      return advance()
    }
    advance()
  }
  async function saveDirect() { if (await validate(EDIT_STEP.rights)) await persist() }
  async function publish() {
    if(!ready||!result)return
    const p = await guarded(() => api<Profile>(url, {action: 'publish', revision:profile!.revision,
      ...(!locked?{review:{active:result.active,version:result.version}}:{}),...(reason.trim()?{note:reason.trim()}:{})}))
    if (p === null) return
    accept(p); setStep(0); setReached(0); setPublished(p.active); setReason('')
    setVersions(await api<Versions>(root + '/part1/' + code + '/versions'))
    note(uiText("Опубликована v") + p.active + uiText(". Новые обращения пойдут по этим правилам, старые сохранят свою версию."))
  }
  async function rollback(number: number, why: string) {
    if(!scenarioSet||reviewStale||scenarioEdits){note(uiText("Сохраните изменения набора сценариев перед публикацией."));return}
    const p = await guarded(() => api<Profile>(url, {action:'rollback',revision:profile!.revision,number,note:why,
      ...(!locked?{review:{active:profile!.active,version:scenarioSet.version}}:{})}))
    if (p === null) return
    accept(p); setVersions(await api<Versions>(root + '/part1/' + code + '/versions'))
    note(uiText("Опубликована v") + p.active + uiText(": сценарий, поля и воронка v") + number + uiText(" на текущих условиях."))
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

  const ready = !!result && !dirty && !reviewStale && result.active===profile.active && result.revision===profile.revision
    && result.version===scenarioSet?.version && result.confirmed && result.failures.length===0
  const different = !changes.empty || rates.length > 0 || fieldDiff.added.length + fieldDiff.removed.length + fieldDiff.changed.length > 0 || fieldDiff.orderChanged
  const needsReason = !!result && result.warnings.length > 0
  const section = {g, onChange: change, issue, marks}

  const checkPanel = <>
    {!locked&&<ProcessRehearsal config={config} fields={fields} active={profile.active} revision={profile.revision} run={run} ask={rehearse} onRule={editRule}/>}
    {scenarioSet && <ScenariosPanel key={scenarioSet.version} set={scenarioSet} fields={fields} run={run} save={saveScenarios} onEdited={setScenarioEdits}/>}
    {result && <CheckResults result={result} g={g} onRule={editRule}/>}
    {result && (!different ? <p>{uiText("Процесс совпадает с опубликованным.")}</p>
      : !result.confirmed ? <p className="bad">{uiText("Подтвердите набор сценариев перед публикацией.")}</p>
      : !ready ? <p className="bad">{uiText("Исправьте нарушенные обязательные сценарии перед публикацией.")}</p> : null)}
  </>

  const publishPanel = <>
    <h2>{uiText("Опубликовать v")}{profile.active + 1}?</h2>
    {different ? <Changes d={changes} before={profile.published} after={g}/> : <p>{uiText("Изменений нет.")}</p>}
    {rates.length > 0 && <div className="check"><b>{uiText("Изменённые тарифы")}</b>
      <small>{rates.map(k => draft.catalog[k].label).join(' · ')}</small>
      <small className="bad">{uiText("Новые цены и остатки начнут действовать сразу, в том числе в открытых диалогах.")}</small></div>}
    {(fieldDiff.added.length + fieldDiff.removed.length + fieldDiff.changed.length > 0 || fieldDiff.orderChanged) &&
      <div className="check"><b>{uiText("Поля")}</b><small>{[fieldDiff.added.length ? uiText("новых ") + fieldDiff.added.length : '',
        fieldDiff.removed.length ? uiText("удалено ") + fieldDiff.removed.length : '', fieldDiff.changed.length ? uiText("изменено ") + fieldDiff.changed.length : '',
        fieldDiff.orderChanged ? uiText("изменён порядок") : ''].filter(Boolean).join(' · ')}{uiText(". Новые поля увидят только новые диалоги.")}</small></div>}
    <p>{uiText("У старых диалогов сохранится их версия. Перед публикацией сервер ещё раз проверит ревизию и обязательные сценарии.")}</p>
    <label>{needsReason ? uiText("Обоснование изменений (обязательно)") : uiText("Комментарий к версии")}
      <textarea maxLength={500} value={reason} required={needsReason} onChange={e => setReason(e.target.value)}
        placeholder={needsReason ? uiText("Почему изменилось поведение: ") + result!.warnings.join(', ') : uiText("Необязательно")}/></label>
  </>
  const publishButton = <>{scenarioEdits && <small className="bad">{uiText("Сохраните изменения набора сценариев перед публикацией.")}</small>}
    <button className="primary" disabled={!ready || !different || scenarioEdits || (needsReason && !reason.trim())} onClick={() => run(publish)}>{uiText("Опубликовать")}</button></>

  const status = <p>{profile.config.profile.title}{uiText(" · Действует v")}{profile.active}{uiText(" · Черновик № ")}{profile.revision} ·
    {dirty ? uiText(" Правки не сохранены") : uiText(" Изменения сохранены")}</p>

  return <>
    <div className="spread"><div><h1>{uiText("Бизнес-процесс")}</h1>{status}</div>
      {!locked && <div className="row" role="group" aria-label={uiText("Способ настройки")}>
        <button aria-pressed={mode === 'wizard'} onClick={() => setMode('wizard')}>{uiText("Пошаговый мастер")}</button>
        <button aria-pressed={mode === 'direct'} onClick={() => setMode('direct')}>{uiText("Прямой редактор")}</button>
      </div>}</div>
    <div className="row">
      <button onClick={() => { if (!dirty || confirm(uiText("Заменить свои правки сохранённым черновиком?"))) run(load) }}>{uiText("Загрузить сохранённый черновик")}</button>
      <button disabled={!before || !different} onClick={restorePublished}>{uiText("Вернуть опубликованный процесс")}</button>
    </div>
    {published !== null && <div className="confirm"><b>{uiText("Опубликована v")}{published}</b>
      {!locked && <button className="primary" onClick={() => go('guest')}>{uiText("Пробное обращение")}</button>}</div>}
    {conflict && <div className="confirm" role="alertdialog" aria-label={uiText("Черновик изменён в другой вкладке")}>
      <b>{uiText("Черновик изменён в другой вкладке")}</b>
      <small>{uiText("Ваши правки не потеряны и остаются на этой странице. Отличия ваших правок от черновика другой вкладки:")}</small>
      <Changes d={diff(conflict.config.pipeline, g)} before={conflict.config.pipeline} after={g}/>
      {catalogChanges(conflict.config.catalog, draft.catalog).length > 0 && <small>{uiText("Отличаются тарифы: ")}{catalogChanges(conflict.config.catalog, draft.catalog).map(k => draft.catalog[k].label).join(', ')}</small>}
      {(() => { const f = fieldChanges(conflict.config.profile.fields, draft.profile.fields)
        return f.added.length + f.removed.length + f.changed.length > 0 || f.orderChanged
          ? <small>{uiText("Отличаются поля: новых ")}{f.added.length}{uiText(", удалённых ")}{f.removed.length}{uiText(", изменённых ")}{f.changed.length}{f.orderChanged ? uiText(", порядок") : ''}.</small> : null })()}
      <div className="row">
        <button className="primary" autoFocus onClick={() => { setProfile(conflict); setConflict(null); setDirty(true)
          note(uiText("Сохраните ещё раз: ваши правки заменят черновик из другой вкладки.")) }}>{uiText("Оставить мои правки")}</button>
        <button onClick={() => { accept(conflict); setConflict(null) }}>{uiText("Загрузить черновик другой вкладки")}</button>
      </div></div>}
    {!locked&&<p className="muted">{processText(locale,'draftStatus')}</p>}
    {reviewStale&&<section className="confirm" role="alert"><p>{processText(locale,'staleReview')}</p>
       <button className="primary" onClick={()=>run(refreshReview)}>{processText(locale,'refresh')}</button></section>}
    {issue && <p className="error" role="alert">{uiText("Что исправить: ")}{issue.text}</p>}

    {mode === 'wizard' ? <div className="split">
      <aside aria-label={uiText("Шаги мастера")}>{STEPS.map((name, i) =>
        <button key={name} aria-pressed={step === i} aria-current={step === i ? 'step' : undefined}
          disabled={i > reached} onClick={() => setStep(i)}>{i + 1}. {uiText(name)}</button>)}
        <small>{uiText("Изменения увидят только новые диалоги.")}</small></aside>
      <article className="panel">
        <h2>{uiText(STEPS[step])}</h2>
        {step === 0 && <><ProfileSummary profile={profile} code={code}/>
          {versions && <HistoryPanel versions={versions} active={profile.published} activeFields={profile.published_config?.profile.fields ?? []} onRollback={(n, why) => run(() => rollback(n, why))}/>}
          <ExchangePanel code={code} draft={draft} revision={profile.revision} published={profile.active} run={run}
            dirty={dirty} onImported={async () => { await load(); note(uiText("Черновик заменён импортом. Проверьте процесс и опубликуйте.")) }}/></>}
        {step === EDIT_STEP.catalog && <CatalogSection catalog={draft.catalog} onChange={changeCatalog} changed={new Set(rates)} issue={issue}/>}
        {step === EDIT_STEP.fields && <FieldsSection fields={draft.profile.fields} contract={profile.contract} catalog={draft.catalog}
          onChange={changeFields} changed={changedFields} issue={issue}/>}
        {step === EDIT_STEP.stages && <StagesSection {...section}/>}
        {step === EDIT_STEP.transitions && <TransitionsSection {...section} fields={fields}/>}
        {step === EDIT_STEP.rights && <RightsSection {...section}/>}
        {step === CHECK && checkPanel}
        {step === PUBLISH && publishPanel}
        <div className="row">
          {step > 0 && <button onClick={() => setStep(step - 1)}>{uiText("Назад")}</button>}
          {step < CHECK && <button className="primary" onClick={() => run(next)}>
            {step === EDIT_STEP.rights ? uiText("Сохранить и проверить маршруты") : uiText("Далее")}</button>}
          {step === CHECK && <button className="primary" disabled={!ready || !different} onClick={advance}>{uiText("К публикации")}</button>}
          {step === PUBLISH && publishButton}
        </div>
      </article></div>
      : <div className="split">
        <aside aria-label={uiText("Разделы")}>{[['catalog', uiText("Каталог")], ['fields', uiText("Поля")], ['stages', uiText("Этапы")], ['transitions', uiText("Переходы")], ['rights', uiText("Права")], ['check', uiText("Проверка")], ['publish', uiText("Публикация")]].map(([id, name]) =>
          <button key={id} onClick={() => document.getElementById('direct-' + id)?.scrollIntoView()}>{name}</button>)}
          <small>{uiText("Все разделы на одной странице. Проверка выполняется при сохранении.")}</small></aside>
        <div className="stack">
          {versions && <article className="panel" id="direct-history"><HistoryPanel versions={versions} active={profile.published} activeFields={profile.published_config?.profile.fields ?? []}
            onRollback={(n, why) => run(() => rollback(n, why))}/></article>}
          <article className="panel" id="direct-catalog"><h2>{uiText("Каталог")}</h2><CatalogSection catalog={draft.catalog} onChange={changeCatalog} changed={new Set(rates)} issue={issue}/></article>
          <article className="panel" id="direct-fields"><h2>{uiText("Поля")}</h2><FieldsSection fields={draft.profile.fields} contract={profile.contract} catalog={draft.catalog}
            onChange={changeFields} changed={changedFields} issue={issue}/></article>
          <article className="panel" id="direct-stages"><h2>{uiText("Этапы")}</h2><StagesSection {...section}/></article>
          <article className="panel" id="direct-transitions"><h2>{uiText("Переходы")}</h2><TransitionsSection {...section} fields={fields}/></article>
          <article className="panel" id="direct-rights"><h2>{uiText("Права")}</h2><RightsSection {...section}/></article>
          <article className="panel" id="direct-check"><h2>{uiText("Проверка")}</h2>
            <div className="row"><button className={dirty ? 'primary' : ''} disabled={!dirty} onClick={() => run(saveDirect)}>{uiText("Сохранить черновик")}</button>
              <button className={dirty ? '' : 'primary'} disabled={dirty} onClick={() => run(async () => {await compareWith(profile)})}>{uiText("Проверить маршруты")}</button></div>
            {checkPanel}</article>
          <article className="panel" id="direct-publish">{publishPanel}<div className="row">{publishButton}</div></article>
        </div></div>}
  </>
}

