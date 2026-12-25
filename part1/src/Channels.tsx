import {useState, useEffect, useRef} from 'react'
import {api, ApiError, root} from './api'
import {callbackUrl, reviewChoices, windowSeconds, enableRefusal, chatCases, uniqueChats} from './channelRules'
import type {ChannelInfo, Review, ReviewGroup, CaseRef} from './channelRules'
import {modeName} from './shared'
import {DeliveryPanel} from './DeliveryPanel'
import {ChannelBot} from './ChannelBot'
import type {Props} from './shared'

type Decision = {group: ReviewGroup, action: 'route' | 'open' | 'handoff', target?: CaseRef}
type Loaded = Record<string, CaseRef[] | 'failed'>
const STALE = new Set(['queue_changed', 'stale_history', 'stale_cases', 'input_not_awaiting_review', 'already_transferred'])
const TITLES = {route: 'Направить в заявку', open: 'Открыть новую заявку', handoff: 'Передать сотруднику'}

/** One channel's settings. The server computes the callback and checks the account and the secrets. */
function ChannelSettings({channel, run, saved}: {channel: ChannelInfo, run: Props['run'], saved: (c: ChannelInfo) => void}) {
  const [enabled, setEnabled] = useState(channel.enabled)
  const [topics, setTopics] = useState(channel.review_topics)
  const [choices, setChoices] = useState(channel.guest_choices)
  const [window, setWindow] = useState(String(channel.collect_seconds))
  const seconds = windowSeconds(window)
  return <section className="panel" aria-label={'Канал ' + channel.provider + ' ' + channel.account}>
    <div className="spread"><h3>{channel.provider} · {channel.account}</h3><small>{channel.enabled ? 'Включён' : 'Выключен'} · профиль {channel.profile}</small></div>
    <div className="line">Адрес для уведомлений<b>{callbackUrl(location.origin, channel.callback)}</b></div>
    <small>Секрет подписи {channel.verification_configured ? 'задан' : 'не задан'} · токен отправки {channel.token_configured ? 'задан' : 'не задан'}. Секреты задаются только в окружении сервера.</small>
    <form className="confirm" onSubmit={e => {
      e.preventDefault()
      if (seconds === null) return
      run(async () => {
        try {
          saved(await api<ChannelInfo>(root + '/channels/' + channel.id, {enabled, review_topics: topics, guest_choices: choices, collect_seconds: seconds}))
        } catch (e) {
          const cause = e instanceof ApiError && enableRefusal(e.code, enabled, channel.provider, channel.verification_configured)
          if (cause) throw Error(cause)
          throw e
        }
      })
    }}>
      <label className="row"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)}/>Включён</label>
      <label className="row"><input type="checkbox" checked={topics} onChange={e => setTopics(e.target.checked)}/>Сообщения на разбор администратору</label>
      <label className="row"><input type="checkbox" checked={choices} onChange={e => setChoices(e.target.checked)}/>Выбор вариантов гостем</label>
      <label>Окно сборки сообщений, с<input inputMode="numeric" value={window} onChange={e => setWindow(e.target.value)} aria-invalid={seconds === null}/></label>
      {seconds === null && <small>Целое число секунд от 0 до 5.</small>}
      <button className="primary" disabled={seconds === null}>Сохранить настройки</button></form>
  </section>
}

export function Channels({code, run, fetch = run, note}: Props & {note: (s: string) => void}) {
  const [channels, setChannels] = useState<ChannelInfo[]>([])
  const [selected, setSelected] = useState<string>()
  const [review, setReview] = useState<Review>()
  const [cases, setCases] = useState<Loaded>({})
  const [provider, setProvider] = useState('instagram')
  const [account, setAccount] = useState('')
  const [decision, decide] = useState<Decision>()
  const [reason, setReason] = useState('')
  const last = useRef<{body: string, id: string} | null>(null)

  async function load() {
    const list = (await api<{channels: ChannelInfo[]}>(root + '/channels')).channels
    setChannels(list); setSelected(s => s ?? list[0]?.id)
  }
  async function casesOf(groups: ReviewGroup[]) {
    const ids = uniqueChats(groups)
    const lists = await Promise.all(ids.map(id => api<Parameters<typeof chatCases>[0]>(root + '/chats/' + id)
      .then(chatCases, () => 'failed' as const)))
    return Object.fromEntries(ids.map((id, i) => [id, lists[i]])) as Loaded
  }
  /** A refresh drops any open decision: it was made against the old queue. */
  async function loadReview(id = selected) {
    if (!id) return
    decide(undefined)
    const page = await api<Review>(root + '/channels/' + id + '/review')
    setReview(page); setCases(await casesOf(page.groups))
  }
  async function moreReview() {
    if (!selected || review?.next_offset == null) return
    const page = await api<Review>(root + '/channels/' + selected + '/review?offset=' + review.next_offset)
    const found = await casesOf(page.groups)
    setReview(r => r && {groups: [...r.groups, ...page.groups.filter(g => !r.groups.some(x => x.input.id === g.input.id))], next_offset: page.next_offset})
    setCases(c => ({...c, ...found}))
  }
  useEffect(() => { fetch(load) }, [])
  useEffect(() => { setReview(undefined); decide(undefined); if (selected) fetch(() => loadReview(selected)) }, [selected])

  async function confirm(d: Decision) {
    const own = cases[d.group.chat_id]
    if (!Array.isArray(own) || !own.length) throw Error('Заявки разговора не загружены. Обновите очередь.')
    const base = {expected_seq: d.group.expected_seq, expected_queue: d.group.expected_queue, reason: reason.trim()}
    const url = root + '/channels/' + selected + '/inbox/' + d.group.input.id + (d.action === 'handoff' ? '/handoff' : '/route')
    const body = d.action === 'route' ? {...base, case_id: d.target!.case_id}
      : d.action === 'open' ? {...base, new_case: true, expected_cases: own.length}
      : {...base, case_id: (d.target ?? own[0]).case_id}
    const key = JSON.stringify([url, body])
    if (last.current?.body !== key) last.current = {body: key, id: crypto.randomUUID()}
    try {
      await api(url, {...body, event_id: last.current.id})
    } catch (e) {
      if (e instanceof ApiError && STALE.has(e.code)) {
        last.current = null; decide(undefined); await loadReview()
        throw Error(e.message + ' Очередь обновлена — примите решение заново.')
      }
      throw e
    }
    last.current = null; decide(undefined); setReason('')
    note(d.action === 'route' ? 'Сообщение направлено в заявку № ' + d.target!.case_number + '.'
      : d.action === 'open' ? 'Открыта заявка № ' + (own.length + 1) + ', сообщение направлено в неё.'
      : 'Диалог передан сотруднику (заявка № ' + (d.target ?? own[0]).case_number + '). Сообщение осталось в очереди разбора и не списано.')
    await loadReview()
  }

  const group = (g: ReviewGroup) => {
    const loaded = cases[g.chat_id]
    const own = Array.isArray(loaded) ? loaded : []
    const can = reviewChoices(g.mode, own.length)
    const refs = (g.input as {refs?: {kind?: string, approved_summary?: string}[]}).refs ?? []
    const pick = (action: Decision['action'], target?: CaseRef) => { decide({group: g, action, target}); setReason('') }
    return <div className="line" key={g.input.id}>
      <div><b>{g.input.body || g.input.kind}</b>
        <small>{modeName[g.mode] ?? g.mode} · заявок в разговоре: {own.length} · ещё сообщений от гостя: {g.pending_count}</small>
        {refs.map((r, i) => <small key={i}>Ссылка: {r.kind ?? 'источник'}{r.approved_summary ? ' · ' + r.approved_summary : ''}</small>)}
        {g.pending.length > 0 && <small>Следом от гостя: {g.pending.map(x => '«' + (x.body || x.kind) + '»').join(', ')}</small>}
        {loaded === 'failed' && <small>Заявки разговора не загрузились. Обновите очередь.</small>}
        {can.why && <small>{can.why}</small>}</div>
      <div className="row">
        {can.route && own.map(c => <button key={c.case_id} onClick={() => pick('route', c)}>{TITLES.route} № {c.case_number}</button>)}
        {can.open && <button onClick={() => pick('open')}>{TITLES.open}</button>}
        {can.handoff && own.length === 1 && <button onClick={() => pick('handoff')}>{TITLES.handoff}</button>}
        {can.handoff && own.length > 1 && own.map(c => <button key={'h' + c.case_id} onClick={() => pick('handoff', c)}>{TITLES.handoff} · № {c.case_number}</button>)}</div>
    </div>
  }

  return <><div className="spread"><h1>Каналы</h1><button onClick={() => run(load)}>Обновить</button></div>
    <form className="row panel" onSubmit={e => {
      e.preventDefault()
      run(async () => { await api(root + '/channels', {provider, account: account.trim(), profile: code}); setAccount(''); note('Канал подключён выключенным. Задайте секреты на сервере и включите его.'); await load() })
    }}>
      <label>Провайдер<select value={provider} onChange={e => setProvider(e.target.value)}>
        <option value="instagram">Instagram</option><option value="telegram">Telegram</option><option value="whatsapp">WhatsApp</option></select></label>
      <label>Аккаунт<input inputMode="numeric" pattern="[1-9][0-9]{0,39}" required value={account} onChange={e => setAccount(e.target.value)}/></label>
      <button className="primary">Подключить канал</button>
      <small>Канал подключается к профилю «{code}». Аккаунт должен быть разрешён организации на сервере.</small></form>
    {!channels.length && <p>Каналов пока нет.</p>}
    {channels.map(c => <ChannelSettings key={[c.id, c.enabled, c.collect_seconds, c.review_topics, c.guest_choices].join(':')} channel={c} run={run}
      saved={next => { setChannels(list => list.map(x => x.id === next.id ? next : x)); note('Настройки канала сохранены.') }}/>)}
    {channels.filter(c => c.provider === 'telegram').map(c => <ChannelBot key={'bot-' + c.id} channel={c} run={run} note={note}/>)}
    {channels.length > 0 && <section className="panel" aria-label="Очередь разбора">
      <div className="spread"><h2>Очередь разбора</h2>
        <div className="row">{channels.length > 1 && <label>Канал<select value={selected} onChange={e => setSelected(e.target.value)}>
          {channels.map(c => <option key={c.id} value={c.id}>{c.provider} · {c.account}</option>)}</select></label>}
          <button onClick={() => run(() => loadReview())}>Обновить очередь</button></div></div>
      <small>Здесь сообщения, которые ассистент не отнёс к заявке сам. Решение проверяется по истории разговора и очереди сообщений гостя.</small>
      {review && !review.groups.length && <p>Сообщений на разбор нет.</p>}
      {review?.groups.map(group)}
      {review?.next_offset != null && <button onClick={() => run(moreReview)}>Показать ещё</button>}
      {decision && <form className="confirm" onSubmit={e => { e.preventDefault(); run(() => confirm(decision)) }}>
        <b>{TITLES[decision.action]}{decision.target ? ' № ' + decision.target.case_number : ''} · «{decision.group.input.body}»</b>
        <label>Причина решения<textarea required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
        <div className="row"><button className="primary" disabled={!reason.trim()}>Подтвердить решение</button>
          <button type="button" onClick={() => decide(undefined)}>Отмена</button></div></form>}
    </section>}
    {selected && <DeliveryPanel key={selected} channel={selected} provider={channels.find(c => c.id === selected)?.provider ?? ''} run={run} fetch={fetch} note={note} changed={() => loadReview()}/>}</>
}
