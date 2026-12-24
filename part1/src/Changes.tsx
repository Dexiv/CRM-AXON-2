import type {Graph} from './api'
import type {Diff} from './graph'
import {title} from './shared'

const FIELD_NAMES: Record<string, string> = {roles: 'права', fields: 'поля', evidence: 'подача', reason_required: 'причина', when: 'условие'}

export function Changes({d, before, after}: {d: Diff, before: Graph | null, after: Graph}) {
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
