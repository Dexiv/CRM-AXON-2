import {t as uiText} from './i18n/locale'
import type {Graph} from './api'
import type {Diff} from './graph'
import {title} from './shared'

const FIELD_NAMES: Record<string, string> = {get roles(){return uiText("права")}, get fields(){return uiText("поля")}, get evidence(){return uiText("подача")}, get reason_required(){return uiText("причина")}, get when(){return uiText("условие")}}

export function Changes({d, before, after}: {d: Diff, before: Graph | null, after: Graph}) {
  const arrow = (g: Graph, e: {from: string, to: string}): string => title(g, e.from) + ' → ' + title(g, e.to)
  const rows: [string, string[]][] = [
    [uiText("Новые этапы"), d.stagesAdded.map(s => s.title)],
    [uiText("Удалённые этапы"), d.stagesRemoved.map(s => s.title)],
    [uiText("Переименованы"), d.stagesRenamed.map(s => s.before + ' → ' + s.after)],
    [uiText("Изменён тип"), d.kindsChanged.map(s => title(after, s.id))],
    [uiText("Начальный этап"), d.initialChanged && before ? [title(before, d.initialChanged.before) + ' → ' + title(after, d.initialChanged.after)] : []],
    [uiText("Порядок колонок"), d.orderChanged ? [uiText("изменён")] : []],
    [uiText("Новые переходы"), d.transitionsAdded.map(e => arrow(after, e))],
    [uiText("Удалённые переходы"), d.transitionsRemoved.map(e => arrow(before ?? after, e))],
    [uiText("Изменённые переходы"), d.transitionsChanged.map(e => arrow(after, e) + ' (' + e.fields.map(f => FIELD_NAMES[f] ?? f).join(', ') + ')')],
  ]
  return <>{rows.filter(([, items]) => items.length).map(([name, items]) =>
    <div className="check" key={name}><b>{name}</b><small>{items.join(' · ')}</small></div>)}</>
}
