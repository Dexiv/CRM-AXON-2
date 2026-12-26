import {t as uiText} from './i18n/locale'
import {useState} from 'react'
import type {Explained} from './graph'
import {
  addCustomField, addStop, moveField, removeField, removeStop, setPackagePrice, setRequired, STAGES,
  updateField, updateRate, valueUsage,
} from './terms'
import type {Catalog, ContractMap, FieldSpec, FieldType, Rate, Stage} from './terms'

const STAGE_NAMES: Record<Stage, string> = {get search(){return uiText("Поиск")}, get quote(){return uiText("Расчёт")}, get request(){return uiText("Регистрация")}}
const TYPE_NAMES: Record<FieldType, string> = {get text(){return uiText("Текст")}, get number(){return uiText("Число")}, get date(){return uiText("Дата")}, get datetime(){return uiText("Дата и время")}, get boolean(){return uiText("Да или нет")}, get choice(){return uiText("Выбор")}}

/** Commits a price as 1234.00 when the user leaves the field; anything else goes to the server as typed. */
function PriceInput({label, value, onCommit}: {label: string, value: string, onCommit: (v: string) => void}) {
  const [text, setText] = useState(value)
  function commit() {
    const v = text.trim().replace(',', '.')
    onCommit(/^\d+(\.\d{1,2})?$/.test(v) ? Number(v).toFixed(2) : v)
  }
  return <label>{label}<input inputMode="decimal" value={text} onChange={e => setText(e.target.value)}
    onBlur={commit} onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); commit() } }}/></label>
}

function RateCard({id, row, catalog, onChange, changed}: {id: string, row: Rate, catalog: Catalog, onChange: (c: Catalog) => void, changed: boolean}) {
  const [day, setDay] = useState('')
  const set = (patch: Partial<Rate>) => onChange(updateRate(catalog, id, patch))
  const sport = row.unit !== undefined
  return <section className={'group' + (changed ? ' changed' : '')} aria-label={uiText("Тариф ") + row.label}>
    <div className="spread"><h3>{row.label}</h3>{changed && <small className="tag">{uiText("изменено")}</small>}</div>
    <small>{sport ? [row.service, row.kind === 'class' ? uiText("занятие ") + row.session_id : uiText("абонемент")].join(' · ')
      : uiText("Категория ") + row.category + uiText(" · взрослых ") + row.adults}</small>
    <div className="row">
      <label>{uiText("Название тарифа")}<input value={row.label} maxLength={100} onChange={e => set({label: e.target.value})}/></label>
      <label>{uiText("Остаток")}<input type="number" min={0} max={10000} value={row.stock}
        onChange={e => set({stock: e.target.value === '' ? 0 : Math.trunc(+e.target.value)})}/></label>
    </div>
    <label>{uiText("Условия")}<input value={row.terms} maxLength={256} onChange={e => set({terms: e.target.value})}/></label>
    {sport && <PriceInput key={id + row.unit} label={uiText("Цена за участника, KGS")} value={row.unit!} onCommit={v => set({unit: v})}/>}
    {!sport && row.nightly !== undefined && <PriceInput key={id + row.nightly} label={uiText("Цена за ночь, KGS")} value={row.nightly} onCommit={v => set({nightly: v})}/>}
    {!sport && row.packages && <div className="row">{Object.entries(row.packages).map(([nights, amount]) =>
      <PriceInput key={nights + amount} label={uiText("Пакет на ") + nights + uiText(" ноч., KGS")} value={amount}
        onCommit={v => onChange(setPackagePrice(catalog, id, nights, v))}/>)}</div>}
    {!sport && <>
      <b>{uiText("Продажи остановлены")}</b>
      {(row.stop_dates ?? []).length ? <div className="row">{row.stop_dates!.map(d =>
        <button type="button" key={d} aria-label={uiText("Убрать дату ") + d} onClick={() => onChange(removeStop(catalog, id, d))}>{d} ✕</button>)}</div>
        : <small>{uiText("Дат остановки нет.")}</small>}
      <div className="row"><label>{uiText("Дата")}<input type="date" value={day} onChange={e => setDay(e.target.value)}/></label>
        <button type="button" disabled={!day} onClick={() => { onChange(addStop(catalog, id, day)); setDay('') }}>{uiText("Остановить продажи")}</button></div>
    </>}
  </section>
}

export function CatalogSection({catalog, onChange, changed, issue}: {catalog: Catalog, onChange: (c: Catalog) => void, changed: Set<string>, issue: Explained | null}) {
  return <>
    <p>{uiText("Тарифы, цены и остатки. Каталог относится к условиям продаж: после публикации новые цены и остатки действуют сразу и для уже открытых диалогов. Состав тарифов задаётся политикой продаж и здесь не меняется.")}</p>
    {issue?.step === 'catalog' && <small className="bad" role="alert">{issue.text}</small>}
    {Object.entries(catalog).map(([id, row]) =>
      <RateCard key={id} id={id} row={row} catalog={catalog} onChange={onChange} changed={changed.has(id)}/>)}
  </>
}

function Values({f, catalog, onChange}: {f: FieldSpec, catalog: Catalog, onChange: (values: string[]) => void}) {
  const [value, setValue] = useState('')
  const values = f.values ?? []
  return <div className="confirm">
    <b>{uiText("Значения")}</b>
    {values.map(v => {
      const used = f.id === 'category' ? valueUsage(catalog, v) : []
      return <div className="line" key={v}><span>{v}</span>
        {used.length ? <small>{uiText("Используется тарифом: ")}{used.map(k => catalog[k].label).join(', ')}</small>
          : <button type="button" aria-label={uiText("Удалить значение ") + v} disabled={values.length <= 1}
            onClick={() => onChange(values.filter(x => x !== v))}>{uiText("Удалить")}</button>}</div>
    })}
    <div className="row"><label>{uiText("Новое значение")}<input value={value} maxLength={80} onChange={e => setValue(e.target.value)}/></label>
      <button type="button" disabled={!value.trim() || values.some(v => v.toLowerCase() === value.trim().toLowerCase())}
        onClick={() => { onChange([...values, value.trim()]); setValue('') }}>{uiText("Добавить значение")}</button></div>
  </div>
}

export function FieldsSection({fields, contract, catalog, onChange, changed, issue}: {
  fields: FieldSpec[], contract: ContractMap, catalog: Catalog, onChange: (f: FieldSpec[]) => void, changed: Set<string>, issue: Explained | null
}) {
  const [title, setTitle] = useState('')
  const [type, setType] = useState<FieldType>('text')
  return <>
    <p>{uiText("Что ассистент собирает у гостя и на каком шаге это обязательно. Системные поля нужны адаптеру расчёта: их нельзя удалить, сменить тип или ослабить их обязательность. Свои поля ассистент собирает, но в правилах переходов они не используются — сервер считает их закрытыми.")}</p>
    {issue?.step === 'fields' && issue.field === undefined && <small className="bad" role="alert">{issue.text}</small>}
    {fields.map((f, i) => {
      const system = f.id in contract
      const minimum = contract[f.id]?.required ?? []
      const flagged = issue?.step === 'fields' && issue.field === i
      return <section key={f.id} className={'group' + (changed.has(f.id) ? ' changed' : '') + (flagged ? ' issue' : '')} aria-label={uiText("Поле ") + f.title}>
        <div className="spread"><b>{TYPE_NAMES[f.type]}{system ? uiText(" · системное") : uiText(" · своё")}</b>
          {changed.has(f.id) && <small className="tag">{uiText("изменено")}</small>}</div>
        <label>{uiText("Название поля ")}{i + 1}<input value={f.title} maxLength={80} onChange={e => onChange(updateField(fields, f.id, {title: e.target.value}))}/></label>
        <div className="row" role="group" aria-label={uiText("Обязательно для поля ") + f.title}>
          {STAGES.map(s => <label className="inline" key={s}><input type="checkbox" checked={f.required.includes(s)}
            disabled={minimum.includes(s)} onChange={e => onChange(setRequired(fields, f.id, s, e.target.checked, contract))}/>
            {STAGE_NAMES[s]}</label>)}
        </div>
        {f.type === 'number' && <div className="row">
          <label>{uiText("Минимум")}<input type="number" value={f.min} onChange={e => onChange(updateField(fields, f.id, {min: Math.trunc(+e.target.value)}))}/></label>
          <label>{uiText("Максимум")}<input type="number" value={f.max} onChange={e => onChange(updateField(fields, f.id, {max: Math.trunc(+e.target.value)}))}/></label>
        </div>}
        {f.type === 'text' && !system && <label>{uiText("Наибольшая длина")}<input type="number" min={1} max={8000} value={f.max_length}
          onChange={e => onChange(updateField(fields, f.id, {max_length: Math.trunc(+e.target.value)}))}/></label>}
        {f.type === 'choice' && <Values f={f} catalog={catalog} onChange={values => onChange(updateField(fields, f.id, {values}))}/>}
        <div className="row">
          <button type="button" aria-label={uiText("Выше: ") + f.title} disabled={i === 0} onClick={() => onChange(moveField(fields, f.id, -1))}>↑</button>
          <button type="button" aria-label={uiText("Ниже: ") + f.title} disabled={i === fields.length - 1} onClick={() => onChange(moveField(fields, f.id, 1))}>↓</button>
          {!system && <button type="button" aria-label={uiText("Удалить поле ") + f.title} onClick={() => onChange(removeField(fields, f.id, contract))}>{uiText("Удалить поле")}</button>}
        </div>
        {flagged && <small className="bad" role="alert">{issue?.text}</small>}
      </section>
    })}
    <form className="row" onSubmit={e => { e.preventDefault(); if (title.trim()) { onChange(addCustomField(fields, title.trim(), type)); setTitle('') } }}>
      <label>{uiText("Новое поле")}<input value={title} maxLength={80} onChange={e => setTitle(e.target.value)} placeholder={uiText("Например, Пожелания к номеру")}/></label>
      <label>{uiText("Тип")}<select value={type} onChange={e => setType(e.target.value as FieldType)}>
        {(['text', 'number', 'date', 'boolean', 'choice'] as FieldType[]).map(t => <option key={t} value={t}>{TYPE_NAMES[t]}</option>)}</select></label>
      <button disabled={!title.trim() || fields.length >= 100}>{uiText("Добавить поле")}</button>
    </form>
  </>
}
