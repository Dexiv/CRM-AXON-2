import {t as uiText,formatLocale as uiFormatLocale} from './i18n/locale'
import {useState} from 'react'
import type {Graph, Versions} from './api'
import {Changes} from './Changes'
import {diff} from './graph'
import {fieldChanges} from './terms'
import type {FieldSpec} from './terms'

/** Version log with comparison against the active version and rollback of script and workflow. */
export function HistoryPanel({versions, active, activeFields, onRollback}: {
  versions: Versions, active: Graph | null, activeFields: FieldSpec[], onRollback: (number: number, reason: string) => void
}) {
  const [open, setOpen] = useState<number | null>(null)
  const [pending, setPending] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const next = (versions.active ?? 0) + 1
  return <section className="group" aria-label={uiText("История версий")}>
    <h3>{uiText("История версий")}</h3>
    {versions.versions.map(v => {
      const current = v.number === versions.active
      return <div key={v.number} className={'line' + (current ? ' changed' : '')}>
        <div><strong>v{v.number}{current ? uiText(" · действует") : ''}</strong>
          <small>{new Date(v.created_at).toLocaleString(uiFormatLocale())} · {v.author ?? uiText("система")} · {v.digest.slice(0, 10)}
            {v.rollback_from ? uiText(" · откат к v") + v.rollback_from : ''}</small>
          {v.note && <small>{v.note}</small>}</div>
        {!current && v.composition.pipeline && <div className="row">
          <button type="button" aria-expanded={open === v.number} onClick={() => setOpen(open === v.number ? null : v.number)}>{uiText("Сравнить v")}{v.number}{uiText(" с действующей")}</button>
          <button type="button" onClick={() => { setPending(v.number); setReason('') }}>{uiText("Вернуть сценарий, поля и воронку v")}{v.number}</button>
        </div>}
        {open === v.number && v.composition.pipeline && <div className="confirm">
          <small>{uiText("Что изменится в процессе при откате к v")}{v.number}:</small>
          <Changes d={diff(active, v.composition.pipeline)} before={active} after={v.composition.pipeline}/>
          {(() => { const f = fieldChanges(activeFields, v.composition.fields)
            return f.added.length + f.removed.length + f.changed.length > 0 || f.orderChanged
              ? <small>{uiText("Поля вернутся к v")}{v.number}{uiText(": новых ")}{f.added.length}{uiText(", удалённых ")}{f.removed.length}{uiText(", изменённых ")}{f.changed.length}.</small>
              : <small>{uiText("Поля в этих версиях совпадают.")}</small> })()}
          <small>{uiText("Каталог, цены и остатки при откате не меняются.")}</small>
        </div>}
        {pending === v.number && <div className="confirm" role="alertdialog" aria-label={uiText("Откат к v") + v.number}
          onKeyDown={e => { if (e.key === 'Escape') setPending(null) }}>
          <b>{uiText("Будет опубликована v")}{next}{uiText(" со сценарием, полями и воронкой v")}{v.number}.</b>
          <small>{uiText("Текущие каталог, цены и остатки сохранятся: они относятся к условиям продаж.")}</small>
          <small className="bad">{uiText("Сохранённый черновик будет заменён конфигурацией отката.")}</small>
          <small>{uiText("Открытые диалоги останутся на своих версиях. Сервер проверит обязательные сценарии.")}</small>
          <label>{uiText("Причина отката")}<textarea maxLength={500} required value={reason} autoFocus onChange={e => setReason(e.target.value)}/></label>
          <div className="row">
            <button type="button" className="primary" disabled={!reason.trim()}
              onClick={() => { onRollback(v.number, reason.trim()); setPending(null) }}>{uiText("Вернуть v")}{v.number}</button>
            <button type="button" onClick={() => setPending(null)}>{uiText("Отмена")}</button>
          </div>
        </div>}
      </div>
    })}
  </section>
}
