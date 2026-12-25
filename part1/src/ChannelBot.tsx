import {useEffect, useRef, useState} from 'react'
import {focusSoon} from './focus'
import {api, root} from './api'
import {greetingProblem, runtimeError, staleGreeting} from './botRules'
import type {Greeting, Runtime} from './botRules'
import {fullTime} from './inboxRules'
import {guarded, message} from './dialogueHooks'
import type {ChannelInfo} from './channelRules'
import type {Run} from './shared'

type Props = {channel: ChannelInfo, run: Run, note: (s: string) => void}

/** What the stand does with this bot now: polling, the channel loop and the model. Read on demand, never secrets. */
function RuntimeStatus({channel}: {channel: ChannelInfo}) {
  const [state, setState] = useState<Runtime | null>(null)
  const [error, setError] = useState('')
  async function load() {
    try { setState(await api<Runtime>(root + '/part1/channels/' + channel.id + '/runtime')); setError('') }
    catch (e) { if (!(e instanceof Error && e.name === 'AbortError')) setError('Состояние не загрузилось: ' + message(e)) }
  }
  useEffect(() => { void load() }, [channel.id])
  const poll = state?.telegram
  const loop = state?.loop
  const problems = [...new Set([runtimeError(poll?.last_error), runtimeError(loop?.last_error)].filter(Boolean))]
  return <div className="stack-tight" aria-label="Состояние бота на стенде" role="group">
    <div className="spread"><h4>Состояние на стенде</h4><button type="button" onClick={() => void load()}>Обновить состояние</button></div>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {state && !state.running && <small>Этот стенд не получает сообщения бота. Запустите стенд с токеном бота в файле окружения (Start.cmd).</small>}
    {state?.running && <dl className="facts">
      <dt>Бот</dt><dd>{poll?.bot ? '@' + poll.bot : 'не определён'}</dd>
      <dt>Последний опрос Telegram</dt><dd>{poll?.last_poll_at ? fullTime(poll.last_poll_at) : 'ещё не было'}</dd>
      <dt>Передано обновлений</dt><dd>{poll?.forwarded ?? 0}{poll?.skipped ? ' · пропущено ' + poll.skipped : ''}</dd>
      <dt>Приветствий отправлено</dt><dd>{loop?.greetings ?? 0}</dd>
      <dt>Сообщений разобрано / ответов отправлено</dt><dd>{loop?.processed ?? 0} / {loop?.delivered ?? 0}</dd>
      <dt>ИИ-ассистент</dt><dd>{state.model.enabled ? 'включён' + (state.model.name ? ' · ' + state.model.name : '')
        : 'выключен: ассистент сразу передаёт диалог сотруднику'}</dd></dl>}
    {problems.map(p => <p key={p} className="inline-error">Последняя ошибка: {p}</p>)}
  </div>
}

/** The text the bot answers to /start, without a model call. The API has no revision: a newer save is detected by its time. */
function GreetingEditor({channel, run, note}: Props) {
  const [saved, setSaved] = useState<Greeting | null>(null)
  const [text, setText] = useState('')
  const [error, setError] = useState('')
  const box = useRef<HTMLTextAreaElement>(null)
  const url = root + '/part1/channels/' + channel.id + '/greeting'
  async function load() { const g = await api<Greeting>(url); setSaved(g); setText(g.text) }
  useEffect(() => { load().catch(e => { if (!(e instanceof Error && e.name === 'AbortError')) setError('Приветствие не загрузилось: ' + message(e)) }) }, [channel.id])
  if (!saved) return error ? <p className="inline-error" role="alert">{error}</p> : null
  const problem = greetingProblem(text, saved.text, saved.limit)
  const save = () => guarded(run, setError)(async () => {
    if (problem) throw Error(problem)
    const now = await api<Greeting>(url)
    if (staleGreeting(saved, now)) {
      setSaved(now); setText(now.text)
      throw Error('Приветствие уже изменил ' + (now.author ?? 'другой администратор') + ' (' + fullTime(now.updated_at) + '). Загружен новый текст — проверьте его и сохраните снова.')
    }
    const next = await api<Greeting>(url, {text: text.trim()})
    setSaved(next); setText(next.text)
    note('Приветствие сохранено: его получит следующий гость, который нажмёт /start.')
    focusSoon(() => box.current)
  })
  return <form className="stack-tight" aria-label="Приветствие бота" onSubmit={e => { e.preventDefault(); save() }}>
    <h4>Приветствие на /start</h4>
    <small>{saved.default ? 'Сейчас действует текст по умолчанию.' : 'Изменено: ' + (saved.author ?? '—') + ' · ' + fullTime(saved.updated_at)}
      {' '}Вместо {saved.placeholder} подставляется название организации. Ассистент должен представляться как ИИ.</small>
    <label>Текст приветствия<textarea ref={box} value={text} maxLength={saved.limit + 100} aria-describedby="greeting-count"
      onChange={e => { setText(e.target.value); setError('') }}/></label>
    <small id="greeting-count">{text.trim().length} / {saved.limit}</small>
    <details><summary>Как сейчас видит гость</summary><p className="greeting-preview">{saved.preview}</p></details>
    {error && <p className="inline-error" role="alert">{error}</p>}
    <button className="primary" disabled={!!problem}>Сохранить приветствие</button>
  </form>
}

/** «Каналы» → a Telegram channel: the stand's runtime, the greeting and short setup help. */
export function ChannelBot({channel, run, note}: Props) {
  return <section className="panel" aria-label={'Telegram-бот ' + channel.account}>
    <h3>Telegram-бот · {channel.account}</h3>
    <RuntimeStatus channel={channel}/>
    <GreetingEditor channel={channel} run={run} note={note}/>
    <details><summary>Как подключить бота</summary>
      <ol>
        <li>Создайте бота у @BotFather и получите токен.</li>
        <li>Токен бота, секрет вебхука и ключ модели хранятся только в файле окружения стенда (part1/.env.stand, вне git) или в
          переменных окружения сервера. На странице их не вводят и не показывают.</li>
        <li>Запустите стенд (Start.cmd): он сам подключит канал этого бота, будет опрашивать Telegram и передавать сообщения ядру
          через проверенный вебхук. На сервере вместо опроса настраивается вебхук с секретом.</li>
        <li>Напишите боту /start — приветствие и диалог появятся во вкладке «Диалоги».</li>
      </ol></details>
  </section>
}
