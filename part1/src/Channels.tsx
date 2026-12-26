import {t as uiText,useLocale} from './i18n/locale'
import {useState, useEffect, useRef} from 'react'
import {api, ApiError, root} from './api'
import type {User} from './api'
import {wc} from './workspace/copy'
import {channelSnapshot,configState} from './workspace/workspaceRules'
import {ChannelMetrics} from './workspace/WorkspaceCenter'
import {callbackUrl, reviewChoices, windowSeconds, enableRefusal, chatCases, uniqueChats, validRevision, sameChannel} from './channelRules'
import type {ChannelInfo, Review, ReviewGroup, CaseRef} from './channelRules'
import {modeName} from './shared'
import {DeliveryPanel} from './DeliveryPanel'
import {ChannelBot} from './ChannelBot'
import type {Props} from './shared'

type Decision = {group: ReviewGroup, action: 'route' | 'open' | 'handoff', target?: CaseRef}
type Loaded = Record<string, CaseRef[] | 'failed'>
const STALE = new Set(['queue_changed', 'stale_history', 'stale_cases', 'input_not_awaiting_review', 'already_transferred'])
const TITLES = {get route(){return uiText("Направить в заявку")}, get open(){return uiText("Открыть новую заявку")}, get handoff(){return uiText("Передать сотруднику")}}

/** One channel's settings. The server computes the callback and checks the account and the secrets. */
function ChannelSettings({channel, profileName, run, saved}: {channel: ChannelInfo, profileName:string, run: Props['run'], saved: (c: ChannelInfo, written:boolean) => void}) {
  const locale=useLocale()
  const [base,setBase]=useState(channel)
  const [enabled, setEnabled] = useState(channel.enabled)
  const [topics, setTopics] = useState(channel.review_topics)
  const [choices, setChoices] = useState(channel.guest_choices)
  const [window, setWindow] = useState(String(channel.collect_seconds))
  const [conflict,setConflict]=useState<ChannelInfo|'needed'|null>(null)
  const seconds = windowSeconds(window)
  const current=conflict&&conflict!=='needed'?conflict:base
  const config=configState(current)
  const yesNo=(value:boolean)=>value?uiText("Да"):uiText("Нет")
  function apply(c:ChannelInfo, keepDraft:boolean, written:boolean){
    setBase(c);setConflict(null);saved(c,written)
    if(!keepDraft){setEnabled(c.enabled);setTopics(c.review_topics);setChoices(c.guest_choices);setWindow(String(c.collect_seconds))}
  }
  async function refreshConflict(){
    setConflict('needed')
    const list=(await api<{channels:ChannelInfo[]}>(root+'/channels')).channels
    const latest=channelSnapshot(list)&&list.find(c=>sameChannel(c,base))
    if(!latest||!validRevision(latest.revision))throw Error(uiText("Не удалось получить актуальную версию. Черновик сохранён в форме."))
    setConflict(latest)
    saved(latest,false)
  }
  return <section className="panel ax-channel-card" aria-label={uiText("Канал ") + channel.provider + ' ' + channel.account}>
    <div className="spread"><div><h3>{channel.provider} · {channel.account}</h3><small>{uiText("Профиль")}: {profileName}</small></div><span className={'ax-config-state '+(conflict==='needed'?'limited':config)}>{conflict==='needed'?uiText("Версия не проверена"):wc(locale,config)}</span></div>
    <div className="line ax-channel-callback">{uiText("Адрес для уведомлений")}<b>{callbackUrl(location.origin, channel.callback)}</b></div><p className="ax-config-foot">{wc(locale,'callbackNote')}</p>
    {conflict!=='needed'&&<small>{uiText("Секрет подписи ")}{current.verification_configured ? uiText("задан") : uiText("не задан")}{uiText(" · токен отправки ")}{current.token_configured ? uiText("задан") : uiText("не задан")}{uiText(". Секреты задаются только в окружении сервера.")} {wc(locale,'noSecrets')}</small>}
    <form className="confirm" onSubmit={e => {
      e.preventDefault()
      if (seconds === null||conflict||!validRevision(base.revision)) return
      run(async () => {
        try {
          const next=await api<ChannelInfo>(root + '/channels/' + channel.id, {enabled, review_topics: topics, guest_choices: choices, collect_seconds: seconds,expected_revision:base.revision})
          if(!channelSnapshot([next])||!sameChannel(next,base)||!validRevision(next.revision))throw Error(uiText("Не удалось получить актуальную версию. Черновик сохранён в форме."))
          apply(next,false,true)
        } catch (e) {
          if(e instanceof ApiError&&e.code==='stale_channel_config'){await refreshConflict();return}
          const cause = e instanceof ApiError && enableRefusal(e.code, enabled, channel.provider, current.verification_configured)
          if (cause) throw Error(cause)
          throw e
        }
      })
    }}>
      <label className="inline"><input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)}/>{uiText("Включён")}</label>
      <label className="inline"><input type="checkbox" checked={topics} onChange={e => setTopics(e.target.checked)}/>{uiText("Сообщения на разбор администратору")}</label>
      <label className="inline"><input type="checkbox" checked={choices} onChange={e => setChoices(e.target.checked)}/>{uiText("Выбор вариантов гостем")}</label>
      <label>{uiText("Окно сборки сообщений, с")}<input inputMode="numeric" value={window} onChange={e => setWindow(e.target.value)} aria-invalid={seconds === null}/></label>
      {seconds === null && <small>{uiText("Целое число секунд от 0 до 5.")}</small>}
      {!validRevision(base.revision)&&<p role="alert" className="inline-error">{uiText("Нет подтверждённой версии настройки. Обновите экран; сохранение отключено.")}</p>}
      {conflict&&<div className="stack-tight">
        <p role="alert" className="inline-error">{uiText("Настройки канала изменились. Черновик не потерян, сохранение не выполнено.")}</p>
        {conflict==='needed'?<button type="button" onClick={()=>run(refreshConflict)}>{uiText("Получить актуальную версию")}</button>:<>
          <b>{uiText("Актуальная версия на сервере")}</b>
          <dl className="facts">
            <dt>{uiText("Включён")}</dt><dd>{yesNo(conflict.enabled)}</dd>
            <dt>{uiText("Сообщения на разбор администратору")}</dt><dd>{yesNo(conflict.review_topics)}</dd>
            <dt>{uiText("Выбор вариантов гостем")}</dt><dd>{yesNo(conflict.guest_choices)}</dd>
            <dt>{uiText("Окно сборки сообщений, с")}</dt><dd>{conflict.collect_seconds}</dd>
          </dl>
          <small>{uiText("Оставить черновик — проверить его относительно актуальной версии и сохранить только отдельным нажатием. Загрузить актуальное — заменить правки.")}</small>
          <div className="row"><button type="button" onClick={()=>apply(conflict,true,false)}>{uiText("Оставить мой черновик")}</button><button type="button" onClick={()=>apply(conflict,false,false)}>{uiText("Загрузить актуальное")}</button></div>
        </>}
      </div>}
      <button className="primary" disabled={seconds === null||!!conflict||!validRevision(base.revision)}>{uiText("Сохранить настройки")}</button></form>
  </section>
}

export function Channels({code,profiles=[], run, fetch = run, note}: Props & {profiles?:User['profiles'];note: (s: string) => void}) {
  const locale=useLocale(),t=(k:Parameters<typeof wc>[1])=>wc(locale,k)
  const [channels, setChannels] = useState<ChannelInfo[]>([])
  const [loadState,setLoadState]=useState<'loading'|'ready'|'error'>('loading'),[reviewState,setReviewState]=useState<'loading'|'ready'|'error'|'idle'>('idle'),[onlyCurrent,setOnlyCurrent]=useState(false)
  const reviewTurn=useRef(0)
  const profileName=(id:string)=>profiles.find(p=>p.code===id)?.title??id
  const visible=onlyCurrent?channels.filter(c=>c.profile===code):channels
  const [selected, setSelected] = useState<string>()
  const [review, setReview] = useState<Review>()
  const [cases, setCases] = useState<Loaded>({})
  const [provider, setProvider] = useState('instagram')
  const [account, setAccount] = useState('')
  const [decision, decide] = useState<Decision>()
  const [reason, setReason] = useState('')
  const last = useRef<{body: string, id: string} | null>(null)

  async function load() {
    setLoadState('loading')
    try{
      const list=(await api<{channels:ChannelInfo[]}>(root+'/channels')).channels
      if(!channelSnapshot(list))throw Error('invalid data')
      setChannels(list);setLoadState('ready');setSelected(s=>list.some(c=>c.id===s)?s:list[0]?.id)
    }catch(e){setLoadState('error');setChannels([]);setSelected(undefined);if(e instanceof ApiError&&e.code==='denied')throw e}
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
    const turn=++reviewTurn.current;decide(undefined);setReview(undefined);setCases({});setReviewState('loading')
    try{
      const page=await api<Review>(root+'/channels/'+id+'/review')
      const details=await casesOf(page.groups)
      if(turn===reviewTurn.current){setReview(page);setCases(details);setReviewState('ready')}
    }catch(e){if(turn===reviewTurn.current){setReviewState('error');if(e instanceof ApiError&&e.code==='denied')throw e}}
  }
  async function moreReview() {
    if (!selected || review?.next_offset == null) return
    const turn=reviewTurn.current
    const page = await api<Review>(root + '/channels/' + selected + '/review?offset=' + review.next_offset)
    const found = await casesOf(page.groups)
    if(turn!==reviewTurn.current)return
    setReview(r => r && {groups: [...r.groups, ...page.groups.filter(g => !r.groups.some(x => x.input.id === g.input.id))], next_offset: page.next_offset})
    setCases(c => ({...c, ...found}))
  }
  useEffect(() => { fetch(load) }, [])
  useEffect(()=>{setSelected(s=>visible.some(c=>c.id===s)?s:visible[0]?.id)},[channels,onlyCurrent,code])
  useEffect(() => { setReview(undefined); decide(undefined);setReviewState('idle');if (selected) fetch(() => loadReview(selected));return()=>{reviewTurn.current++} }, [selected])

  async function confirm(d: Decision) {
    const own = cases[d.group.chat_id]
    if (!Array.isArray(own) || !own.length) throw Error(uiText("Заявки разговора не загружены. Обновите очередь."))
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
        throw Error(e.message + uiText(" Очередь обновлена — примите решение заново."))
      }
      throw e
    }
    last.current = null; decide(undefined); setReason('')
    note(d.action === 'route' ? uiText("Сообщение направлено в заявку № ") + d.target!.case_number + '.'
      : d.action === 'open' ? uiText("Открыта заявка № ") + (own.length + 1) + uiText(", сообщение направлено в неё.")
      : uiText("Диалог передан сотруднику (заявка № ") + (d.target ?? own[0]).case_number + uiText("). Сообщение осталось в очереди разбора и не списано."))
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
        <small>{modeName[g.mode] ?? g.mode}{uiText(" · заявок в разговоре: ")}{own.length}{uiText(" · ещё сообщений от гостя: ")}{g.pending_count}</small>
        {refs.map((r, i) => <small key={i}>{uiText("Ссылка: ")}{r.kind ?? uiText("источник")}{r.approved_summary ? ' · ' + r.approved_summary : ''}</small>)}
        {g.pending.length > 0 && <small>{uiText("Следом от гостя: ")}{g.pending.map(x => '«' + (x.body || x.kind) + '»').join(', ')}</small>}
        {loaded === 'failed' && <small>{uiText("Заявки разговора не загрузились. Обновите очередь.")}</small>}
        {can.why && <small>{can.why}</small>}</div>
      <div className="row">
        {can.route && own.map(c => <button key={c.case_id} onClick={() => pick('route', c)}>{TITLES.route} № {c.case_number}</button>)}
        {can.open && <button onClick={() => pick('open')}>{TITLES.open}</button>}
        {can.handoff && own.length === 1 && <button onClick={() => pick('handoff')}>{TITLES.handoff}</button>}
        {can.handoff && own.length > 1 && own.map(c => <button key={'h' + c.case_id} onClick={() => pick('handoff', c)}>{TITLES.handoff} · № {c.case_number}</button>)}</div>
    </div>
  }

  return <><div className="spread"><h1>{uiText("Каналы")}</h1><button onClick={() => run(load)}>{uiText("Обновить")}</button></div>
    <section className="panel ax-channel-overview" aria-label={t('configTitle')}><div className="spread"><div><h2>{t('configTitle')}</h2><p className="ax-config-foot">{t('channelsScope')}</p></div><span className="ax-config-state disabled">{t('selectedProfile')}: {profileName(code)}</span></div>
      {loadState==='loading'?<p role="status">{t('configLoad')}</p>:loadState==='error'?<p role="alert" className="ax-config-attention">{t('configError')}</p>:<ChannelMetrics channels={channels} locale={locale}/>}
      <ol className="ax-channel-steps"><li>{t('setupStep1')}<small>{t('channelCreateHint')}</small></li><li>{t('setupStep2')}<small>{t('noSecrets')}</small></li><li>{t('setupStep3')}<small>{t('configNote')}</small></li></ol>
    </section>
    <form className="row panel ax-channel-create" onSubmit={e => {
      e.preventDefault()
      run(async () => { await api(root + '/channels', {provider, account: account.trim(), profile: code}); setAccount(''); note(t('channelCreated')); await load() })
    }}>
      <h2>{t('channelCreate')}</h2><label>{uiText("Провайдер")}<select aria-label={uiText("Провайдер")} value={provider} onChange={e => setProvider(e.target.value)}>
        <option value="instagram">Instagram</option><option value="telegram">Telegram</option><option value="whatsapp">WhatsApp</option></select></label>
      <label>{uiText("Аккаунт")}<input aria-label={uiText("Аккаунт")} inputMode="numeric" pattern="[1-9][0-9]{0,39}" required value={account} onChange={e => setAccount(e.target.value)}/></label>
      <button className="primary" disabled={loadState!=='ready'}>{uiText("Подключить канал")}</button>
      <small>{uiText("Канал подключается к профилю «")}{profileName(code)}{uiText("». Аккаунт должен быть разрешён организации на сервере.")}</small></form>
    {loadState==='ready'&&<div className="ax-channel-filter"><label>{t('channelsFilter')}<select aria-label={t('channelsFilter')} value={onlyCurrent?'current':'all'} onChange={e=>setOnlyCurrent(e.target.value==='current')}><option value="all">{t('channelsScope')}</option><option value="current">{t('channelsCurrent')} · {profileName(code)}</option></select></label><span>{visible.length} / {channels.length}</span></div>}
    {loadState==='ready'&&!channels.length&&<p className="panel">{uiText("Каналов пока нет.")} {t('configNoRecords')}</p>}
    {loadState==='ready'&&channels.length>0&&!visible.length&&<p className="panel">{t('channelFilteredEmpty')}</p>}
    {loadState==='ready'&&visible.map(c=><div className="ax-channel-bundle" key={c.id}><ChannelSettings channel={c} profileName={profileName(c.profile)} run={run}
      saved={(next,written) => { setChannels(list => list.map(x => x.id === next.id ? next : x)); if(written)note(uiText("Настройки канала сохранены.")) }}/>{c.provider==='telegram'&&<ChannelBot channel={c} run={run} note={note}/>}</div>)}
    {loadState==='ready'&&visible.length > 0 && <section className="panel" aria-label={uiText("Очередь разбора")}>
      <div className="spread"><h2>{uiText("Очередь разбора")}</h2>
        <div className="row">{visible.length > 1 && <label>{uiText("Канал")}<select aria-label={uiText("Канал")} value={selected??''} onChange={e => setSelected(e.target.value)}>
          {visible.map(c => <option key={c.id} value={c.id}>{c.provider} · {c.account} · {profileName(c.profile)}</option>)}</select></label>}
          {visible.length===1&&<small>{t('selectedChannel')}: {visible[0].provider} · {visible[0].account} · {profileName(visible[0].profile)}</small>}
          <button onClick={() => run(() => loadReview())}>{uiText("Обновить очередь")}</button></div></div>
      <small>{uiText("Здесь сообщения, которые ассистент не отнёс к заявке сам. Решение проверяется по истории разговора и очереди сообщений гостя.")}</small>
      {reviewState==='loading'&&<p role="status">{t('reviewLoad')}</p>}
      {reviewState==='error'&&<p className="ax-config-attention" role="alert">{t('reviewError')}</p>}
      {reviewState==='ready'&&review && !review.groups.length && <p>{uiText("Сообщений на разбор нет.")}</p>}
      {review?.groups.map(group)}
      {review?.next_offset != null && <button onClick={() => run(moreReview)}>{uiText("Показать ещё")}</button>}
      {decision && <form className="confirm" onSubmit={e => { e.preventDefault(); run(() => confirm(decision)) }}>
        <b>{TITLES[decision.action]}{decision.target ? ' № ' + decision.target.case_number : ''} · «{decision.group.input.body}»</b>
        <label>{uiText("Причина решения")}<textarea required maxLength={500} value={reason} onChange={e => setReason(e.target.value)}/></label>
        <div className="row"><button className="primary" disabled={!reason.trim()}>{uiText("Подтвердить решение")}</button>
          <button type="button" onClick={() => decide(undefined)}>{uiText("Отмена")}</button></div></form>}
    </section>}
    {loadState==='ready'&&selected&&visible.some(c=>c.id===selected)&&<DeliveryPanel key={selected} channel={selected} provider={channels.find(c => c.id === selected)?.provider ?? ''} run={run} fetch={fetch} note={note} changed={() => loadReview()}/>}</>
}
