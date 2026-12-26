import {t as uiText,useLocale} from './i18n/locale'
import {useEffect, useRef, useState} from 'react'
import {focusSoon} from './focus'
import {STAND} from './build'
import {wc} from './workspace/copy'
import {api, ApiError, root} from './api'
import {greetingProblem, runtimeError, validGreeting} from './botRules'
import type {Greeting, Runtime} from './botRules'
import {fullTime} from './inboxRules'
import {guarded, message} from './dialogueHooks'
import type {ChannelInfo} from './channelRules'
import type {Run} from './shared'

type Props = {channel: ChannelInfo, run: Run, note: (s: string) => void}

/** What the stand does with this bot now: polling, the channel loop and the model. Read on demand, never secrets. */
function RuntimeStatus({channel}: {channel: ChannelInfo}) {
  const locale=useLocale(),[state, setState] = useState<Runtime | null>(null),[loading,setLoading]=useState(true)
  const turn=useRef(0)
  const [error, setError] = useState('')
  async function load() {
    const ticket=++turn.current;setLoading(true);setError('');setState(null)
    try { const r=await api<Runtime>(root + '/part1/channels/' + channel.id + '/runtime');if(r.channel_id!==channel.id||typeof r.running!=='boolean')throw Error('invalid runtime');if(ticket===turn.current)setState(r) }
    catch (e) { if (ticket===turn.current&&!(e instanceof Error && e.name === 'AbortError')) setError(uiText("Состояние не загрузилось: ") + message(e)) }
    finally{if(ticket===turn.current)setLoading(false)}
  }
  useEffect(() => { void load();return()=>{turn.current++} }, [channel.id])
  const poll = state?.telegram
  const loop = state?.loop
  const problems = [...new Set([runtimeError(poll?.last_error), runtimeError(loop?.last_error)].filter(Boolean))]
  const observations:Record<string,readonly [string,string,string]>={
    disabled:['Канал выключен.','Канал өчүрүлгөн.','Channel disabled.'],
    not_started:['Локальный процесс не запущен.','Жергиликтүү процесс иштетилген эмес.','Local process not started.'],
    unobserved:['Внешний воркер не наблюдается из веб-процесса. Это не означает, что он остановлен.','Тышкы воркер веб-процесстен байкалбайт. Бул анын токтогонун билдирбейт.','External worker unobserved by the web process. This is not proof it has stopped.'],
    stopped:['Локальный процесс остановлен.','Жергиликтүү процесс токтотулган.','Local process stopped.'],
    starting:['Процесс запущен; ещё нет первого наблюдения.','Процесс иштетилди; алгачкы байкоо жок.','Process started; no observation yet.'],
    degraded:['Последний цикл с ошибкой. Проверьте состояние.','Акыркы цикл ката менен. Абалды текшериңиз.','Last cycle had an error. Check status.'],
    stale:['Нет свежего наблюдения работы.','Иштөө боюнча жаңы байкоо жок.','No recent activity observation.'],
    observed:['Локальная активность наблюдается; это не сетевой тест.','Жергиликтүү активдүүлүк байкалууда; бул тармак тести эмес.','Local activity observed; not a network test.'],
  }
  const observation=state?.observation&&Object.hasOwn(observations,state.observation)?observations[state.observation][locale==='ru'?0:locale==='ky'?1:2]:null
  return <div className="stack-tight" aria-label={uiText("Состояние бота на стенде")} role="group">
    <div className="spread"><h4>{uiText("Состояние на стенде")}</h4><button type="button" disabled={loading} onClick={() => void load()}>{uiText("Обновить состояние")}</button></div>
    {loading&&<p role="status">{wc(locale,'botRuntimeLoad')}</p>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {state&&<small role="status">{observation??wc(locale,'botUnknown')} {state.observation==='not_started'&&STAND&&uiText("Этот стенд не получает сообщения бота. Только для явного запуска Telegram с настроенным токеном используйте Start.cmd --channels.")}</small>}
    {state?.running && <dl className="facts">
      <dt>{uiText("Бот")}</dt><dd>{poll?.bot ? '@' + poll.bot : uiText("не определён")}</dd>
      <dt>{uiText("Последний опрос Telegram")}</dt><dd>{poll?.last_poll_at ? fullTime(poll.last_poll_at) : uiText("ещё не было")}</dd>
      <dt>{uiText("Передано обновлений")}</dt><dd>{poll?.forwarded ?? '—'}{poll?.skipped ? uiText(" · пропущено ") + poll.skipped : ''}</dd>
      <dt>{uiText("Приветствий отправлено")}</dt><dd>{loop?.greetings ?? '—'}</dd>
      <dt>{uiText("Сообщений разобрано / ответов отправлено")}</dt><dd>{loop?.processed ?? '—'} / {loop?.delivered ?? '—'}</dd></dl>}
    {state&&<dl className="facts"><dt>{uiText("ИИ-ассистент")}</dt><dd>{state.model.enabled ? wc(locale,'botModelConfigured') + (state.model.name ? ' · ' + state.model.name : '')
        : uiText("выключен: ассистент сразу передаёт диалог сотруднику")}</dd></dl>}
    {problems.map(p => <p key={p} className="inline-error">{uiText("Последняя ошибка: ")}{p}</p>)}
  </div>
}

/** The text the bot answers to /start, without a model call. CAS conflicts keep the local draft. */
function GreetingEditor({channel, run, note}: Props) {
  const locale=useLocale(),[saved, setSaved] = useState<Greeting | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const [conflict,setConflict]=useState<Greeting|'needed'|null>(null)
  const box = useRef<HTMLTextAreaElement>(null)
  const url = root + '/part1/channels/' + channel.id + '/greeting'
  async function read(){
    const g=await api<Greeting>(url)
    if(!validGreeting(g,channel.id))throw Error(uiText("Нет подтверждённой версии настройки. Обновите экран; сохранение отключено."))
    return g
  }
  async function load() { const g = await read(); setSaved(g); setText(g.text);setConflict(null) }
  function retry(){setError('');void load().catch(e => { if (!(e instanceof Error && e.name === 'AbortError')) setError(uiText("Приветствие не загрузилось: ") + message(e)) })}
  useEffect(retry,[channel.id])
  if (!saved) return error ? <div><p className="inline-error" role="alert">{error}</p><button type="button" onClick={retry}>{wc(locale,'refresh')}</button></div> : <p role="status">{wc(locale,'greetingLoading')}</p>
  const problem = greetingProblem(text, saved.text, saved.limit)
  function useCurrent(g:Greeting,keepDraft:boolean){
    setSaved(g);setConflict(null);setError('')
    if(!keepDraft)setText(g.text)
    focusSoon(()=>box.current)
  }
  async function refreshConflict(){setConflict('needed');setConflict(await read())}
  const save = () => guarded(run, setError)(async () => {
    if (problem||conflict) return
    try{
      const next = await api<Greeting>(url, {text: text.trim(),expected_revision:saved.revision})
      if(!validGreeting(next,channel.id))throw Error(uiText("Не удалось получить актуальную версию. Черновик сохранён в форме."))
      useCurrent(next,false)
      note(uiText("Приветствие сохранено: его получит следующий гость, который нажмёт /start."))
    } catch(e){
      if(e instanceof ApiError&&e.code==='stale_channel_greeting'){await refreshConflict();return}
      throw e
    }
  })
  return <form className="stack-tight" aria-label={uiText("Приветствие бота")} onSubmit={e => { e.preventDefault(); save() }}>
    <h4>{uiText("Приветствие на /start")}</h4>
    <small>{saved.default ? uiText("Сейчас действует текст по умолчанию.") : uiText("Изменено: ") + (saved.author ?? '—') + ' · ' + fullTime(saved.updated_at)}
      {' '}{uiText("Вместо ")}{saved.placeholder}{uiText(" подставляется название организации. Ассистент должен представляться как ИИ.")}</small>
    <label>{uiText("Текст приветствия")}<textarea ref={box} value={text} maxLength={saved.limit + 100} aria-describedby={'greeting-count-'+channel.id}
      onChange={e => { setText(e.target.value); setError('') }}/></label>
    <small id={'greeting-count-'+channel.id}>{text.trim().length} / {saved.limit}</small>
    {conflict!=='needed'&&<details><summary>{uiText("Как сейчас видит гость")}</summary><p className="greeting-preview">{(conflict||saved).preview}</p></details>}
    {error && <p className="inline-error" role="alert">{error}</p>}
    {conflict&&<div className="stack-tight">
      <p role="alert" className="inline-error">{uiText("Приветствие изменилось. Черновик не потерян, сохранение не выполнено.")}</p>
      {conflict==='needed'?<button type="button" onClick={()=>guarded(run,setError)(refreshConflict)}>{uiText("Получить актуальную версию")}</button>:<>
        <b>{uiText("Актуальная версия на сервере")}</b>
        <small>{conflict.author??'—'} · {fullTime(conflict.updated_at)}</small><p className="greeting-preview">{conflict.text}</p>
        <small>{uiText("Оставить черновик — проверить его относительно актуальной версии и сохранить только отдельным нажатием. Загрузить актуальное — заменить правки.")}</small>
        <div className="row"><button type="button" onClick={()=>useCurrent(conflict,true)}>{uiText("Оставить мой черновик")}</button><button type="button" onClick={()=>useCurrent(conflict,false)}>{uiText("Загрузить актуальное")}</button></div>
      </>}
    </div>}
    <button className="primary" disabled={!!problem||!!conflict}>{uiText("Сохранить приветствие")}</button>
  </form>
}

/** «Каналы» → a Telegram channel: the stand's runtime, the greeting and short setup help. */
export function ChannelBot({channel, run, note}: Props) {
  return <section className="panel" aria-label={uiText("Telegram-бот ") + channel.account}>
    <h3>{uiText("Telegram-бот · ")}{channel.account}</h3>
    <RuntimeStatus channel={channel}/>
    <GreetingEditor channel={channel} run={run} note={note}/>
    <details><summary>{uiText("Как подключить бота")}</summary>
      <ol>
        <li>{uiText("Создайте бота у @BotFather и получите токен.")}</li>
        <li>{uiText("Токен бота, секрет вебхука и ключ модели хранятся только в файле окружения стенда (part1/.env.stand, вне git) или в переменных окружения сервера. На странице их не вводят и не показывают.")}</li>
        <li>{uiText("При намеренном включении Telegram запустите Start.cmd --channels с настроенным токеном: стенд опрашивает Telegram и передаёт сообщения ядру через проверенный вебхук. Обычный Start.cmd запускает веб-чат без Telegram. На сервере вместо опроса настраивается вебхук с секретом.")}</li>
        <li>{uiText("Напишите боту /start — приветствие и диалог появятся во вкладке «Диалоги».")}</li>
      </ol></details>
  </section>
}
