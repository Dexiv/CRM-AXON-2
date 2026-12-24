import {useState} from 'react'
import type {Graph, Versions} from './api'
import {Changes} from './Changes'
import {diff} from './graph'

/** Version log with comparison against the active version and rollback of script and workflow. */
export function HistoryPanel({versions, active, onRollback}: {
  versions: Versions, active: Graph | null, onRollback: (number: number, reason: string) => void
}) {
  const [open, setOpen] = useState<number | null>(null)
  const [pending, setPending] = useState<number | null>(null)
  const [reason, setReason] = useState('')
  const next = (versions.active ?? 0) + 1
  return <section className="group" aria-label="История версий">
    <h3>История версий</h3>
    {versions.versions.map(v => {
      const current = v.number === versions.active
      return <div key={v.number} className={'line' + (current ? ' changed' : '')}>
        <div><strong>v{v.number}{current ? ' · действует' : ''}</strong>
          <small>{new Date(v.created_at).toLocaleString('ru-RU')} · {v.author ?? 'система'} · {v.digest.slice(0, 10)}
            {v.rollback_from ? ' · откат к v' + v.rollback_from : ''}</small>
          {v.note && <small>{v.note}</small>}</div>
        {!current && v.composition.pipeline && <div className="row">
          <button type="button" aria-expanded={open === v.number} onClick={() => setOpen(open === v.number ? null : v.number)}>
            Сравнить v{v.number} с действующей</button>
          <button type="button" onClick={() => { setPending(v.number); setReason('') }}>Вернуть сценарий и воронку v{v.number}</button>
        </div>}
        {open === v.number && v.composition.pipeline && <div className="confirm">
          <small>Что изменится в процессе при откате к v{v.number}:</small>
          <Changes d={diff(active, v.composition.pipeline)} before={active} after={v.composition.pipeline}/>
          <small>Каталог, цены и остатки при откате не меняются.</small>
        </div>}
        {pending === v.number && <div className="confirm" role="alertdialog" aria-label={'Откат к v' + v.number}
          onKeyDown={e => { if (e.key === 'Escape') setPending(null) }}>
          <b>Будет опубликована v{next} со сценарием и воронкой v{v.number}.</b>
          <small>Текущие каталог, цены и остатки сохранятся: они относятся к условиям продаж.</small>
          <small className="bad">Сохранённый черновик будет заменён конфигурацией отката.</small>
          <small>Открытые диалоги останутся на своих версиях. Сервер проверит обязательные сценарии.</small>
          <label>Причина отката<textarea maxLength={500} required value={reason} autoFocus onChange={e => setReason(e.target.value)}/></label>
          <div className="row">
            <button type="button" className="primary" disabled={!reason.trim()}
              onClick={() => { onRollback(v.number, reason.trim()); setPending(null) }}>Вернуть v{v.number}</button>
            <button type="button" onClick={() => setPending(null)}>Отмена</button>
          </div>
        </div>}
      </div>
    })}
  </section>
}
