import {t as uiText} from '../i18n/locale'
import {w} from './workbench'
/** Queue presets change server filters, never just the rows on the loaded page. */
export type Attention = ''|'takeover'|'sales'|'review'
export type QueueFilters = {version: string, mode: string, closed: string, search: string, overdue: boolean, attention?:Attention}
export const clearFilters: QueueFilters = {version: '', mode: '', closed: 'all', search: '', overdue: false}
export const presets = [
  {id: 'all', get label(){return uiText("Все обращения")}, mode: '', closed: 'all', overdue: false, attention: ''},
  {id: 'waiting', get label(){return uiText("Ждут сотрудника")}, mode: 'waiting', closed: '0', overdue: false, attention: ''},
  {id: 'work', get label(){return uiText("В работе у команды")}, mode: 'human', closed: '0', overdue: false, attention: ''},
  {id: 'late', get label(){return uiText("С истёкшим сроком")}, mode: '', closed: '0', overdue: true, attention: ''},
  {id: 'takeover', get label(){return w('attentionTake')}, mode: 'waiting', closed: '0', overdue: false, attention: 'takeover'},
  {id: 'sales', get label(){return w('attentionSales')}, mode: '', closed: '0', overdue: false, attention: 'sales'},
  {id: 'review', get label(){return w('attentionReview')}, mode: '', closed: 'all', overdue: false, attention: 'review'},
] as const
export type Preset = typeof presets[number]
/** Keep the search and profile version when moving between work queues. */
export function applyPreset(current: QueueFilters, preset: Preset): QueueFilters {
  return {...current, mode: preset.mode, closed: preset.closed, overdue: preset.overdue, attention:preset.attention}
}
export function matchesPreset(current: QueueFilters, preset: Preset) {
  return current.mode === preset.mode && current.closed === preset.closed && current.overdue === preset.overdue && (current.attention??'')===preset.attention
}
export function queueParams(profile: string, f: QueueFilters, cursor?: string) {
  const p = new URLSearchParams({profile, closed: f.closed, limit: '50'})
  if (f.version) p.set('version', f.version)
  if (f.mode) p.set('mode', f.mode)
  if (f.search.trim()) p.set('q', f.search.trim())
  if (f.overdue) p.set('overdue', '1')
  if (f.attention) p.set('attention',f.attention)
  if (cursor) p.set('cursor', cursor)
  return p
}
/** A row edited between cursor pages can reappear. Keep the first position and show it once. */
export function appendPage<T extends {id: string}>(current: T[], next: T[]): T[] {
  const byId = new Map(current.map(row => [row.id, row]))
  next.forEach(row => byId.set(row.id, row))
  return [...byId.values()]
}
/** Public/role-restricted cases may have no visible stage. Never silently drop them from the board. */
export function boardGroups<T extends {deal_stage: string | null}>(stages: {id: string, title: string}[], rows: T[]) {
  const byStage = new Map(stages.map(s => [s.id, {id: s.id, title: s.title, rows: [] as T[]}]))
  const other = {id: null, title: uiText("Без доступного этапа"), rows: [] as T[]}
  rows.forEach(row => (row.deal_stage === null ? other : byStage.get(row.deal_stage) ?? other).rows.push(row))
  return [...byStage.values(), ...(other.rows.length ? [other] : [])]
}
