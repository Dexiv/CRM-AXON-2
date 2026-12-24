import {useState} from 'react'
import {api, root} from './api'
import type {Config, Graph} from './api'
import {Changes} from './Changes'
import {diff, explainError} from './graph'
import {catalogChanges, fieldChanges} from './terms'
import type {Catalog, FieldSpec} from './terms'

type Preview = {ok: boolean, error?: string, stages?: string[], applied: boolean, revision: number,
  editable?: {pipeline: Graph, catalog: Catalog, fields: FieldSpec[]}}

const FILE_ERRORS: Record<string, string> = {
  'exchange.code': 'Файл выгружен из другого профиля.',
  'exchange.format': 'Неизвестный формат файла.',
  'exchange.editable': 'В файле нет нужных частей процесса.',
}

function explainFile(p: Preview, draft: Config): string {
  if (!p.error) return ''
  if (p.error in FILE_ERRORS) return FILE_ERRORS[p.error]
  if (p.error.startsWith('exchange')) return 'Файл не в формате AXON или содержит лишние данные, например идентификатор чужой организации.'
  return explainError({error: p.error, stages: p.stages ?? []}, p.editable?.pipeline ?? draft.pipeline).text
}

/** Export of the published snapshot and a checked import into this profile's draft. */
export function ExchangePanel({code, draft, revision, published, run, onImported, dirty = false}: {
  code: string, draft: Config, revision: number, published: number | null, dirty?: boolean,
  run: (job: () => Promise<void>) => void, onImported: () => Promise<void>
}) {
  const [file, setFile] = useState<unknown>()
  const [preview, setPreview] = useState<Preview>()
  const url = root + '/part1/' + code
  async function download() {
    const snapshot = await api<object>(url + '/export')
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([JSON.stringify(snapshot, null, 2)], {type: 'application/json'}))
    link.download = code + '-v' + published + '.json'
    link.click()
    URL.revokeObjectURL(link.href)
  }
  async function check(content: unknown) {
    setFile(content)
    setPreview(await api<Preview>(url + '/import', {revision, file: content, apply: false}))
  }
  async function apply() {
    if (dirty && !confirm('Несохранённые правки будут заменены импортом. Продолжить?')) return
    await api<Preview>(url + '/import', {revision, file, apply: true})
    setFile(undefined); setPreview(undefined)
    await onImported()
  }
  function read(input: HTMLInputElement) {
    const chosen = input.files?.[0]
    if (!chosen) return
    run(async () => {
      let content: unknown
      try { content = JSON.parse(await chosen.text()) } catch { throw Error('Файл не читается как JSON.') }
      await check(content)
    })
  }
  const incoming = preview?.editable
  const rates = incoming ? catalogChanges(draft.catalog, incoming.catalog) : []
  const fields = incoming ? fieldChanges(draft.profile.fields, incoming.fields) : null
  return <section className="group" aria-label="Обмен профилями">
    <h3>Обмен профилями</h3>
    <small>В файл попадают только воронка, каталог и поля опубликованной версии: без данных организации и ассистента.</small>
    <div className="row">
      <button type="button" disabled={!published} onClick={() => run(download)}>Скачать опубликованную версию</button>
      <label>Файл профиля<input type="file" accept="application/json,.json" onChange={e => read(e.currentTarget)}/></label>
    </div>
    {preview && <div className="confirm" role="status">
      {preview.ok ? <b className="ok">Проверка пройдена</b> : <b className="bad">Файл не подходит: {explainFile(preview, draft)}</b>}
      {incoming && <><small>Чем черновик станет отличаться от сохранённого:</small>
        <Changes d={diff(draft.pipeline, incoming.pipeline)} before={draft.pipeline} after={incoming.pipeline}/>
        {rates.length > 0 && <small>Изменятся тарифы: {rates.join(', ')}</small>}
        {fields && (fields.added.length + fields.removed.length + fields.changed.length > 0) &&
          <small>Поля: новых {fields.added.length}, удалённых {fields.removed.length}, изменённых {fields.changed.length}</small>}</>}
      {preview.ok && <div className="row">
        <button type="button" className="primary" onClick={() => run(apply)}>Импортировать в черновик</button>
        <button type="button" onClick={() => setPreview(undefined)}>Отмена</button></div>}
    </div>}
  </section>
}
