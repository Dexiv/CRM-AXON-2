import {t as uiText} from './i18n/locale'
import type {FormValues, IntakeField} from './staffIntakeRules'

/** E01: one input per profile field, typed by the field definition; the server validates again. */
export function IntakeFields({fields, values, set}: {fields: IntakeField[], values: FormValues, set: (v: FormValues) => void}) {
  const put = (id: string, value: string | boolean) => set({...values, [id]: value})
  return <div className="stack-tight">{fields.map(f => {
    const title = f.title + (f.private ? uiText(" · приватное поле") : '')
    const value = values[f.id]
    if (f.type === 'boolean') return <label key={f.id} className="inline">
      <input type="checkbox" checked={value === true} onChange={e => put(f.id, e.target.checked)}/>{title}</label>
    if (f.type === 'choice') return <label key={f.id}>{title}<select value={String(value ?? '')} onChange={e => put(f.id, e.target.value)}>
      <option value="">{uiText("Не указано")}</option>{(f.values ?? []).map(v => <option key={v} value={v}>{v}</option>)}</select></label>
    const kind = f.type === 'number' ? 'number' : f.type === 'date' ? 'date' : f.type === 'datetime' ? 'datetime-local' : 'text'
    return <label key={f.id}>{title}<input type={kind} value={String(value ?? '')} min={f.min} max={f.max} maxLength={f.max_length}
      onChange={e => put(f.id, e.target.value)}/></label>
  })}</div>
}
