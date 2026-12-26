import {t as uiText} from './i18n/locale'
import {validRevision} from './channelRules'
/** «Каналы» → Telegram bot: the runtime status codes of the stand (telegram_poll.py, channel_loop.py) and the greeting. */
export type LoopStatus = {running: boolean, last_run_at: string | null, last_error: string, greetings: number, processed: number, delivered: number}
export type PollStatus = {running: boolean, bot: string, last_poll_at: string | null, last_error: string, forwarded: number, skipped: number}
export type RuntimeObservation = "disabled"|"not_started"|"unobserved"|"stopped"|"starting"|"degraded"|"stale"|"observed"
export type Runtime = {channel_id: string, running: boolean, loop: LoopStatus | null, telegram: PollStatus | null,
  observation?:RuntimeObservation,model: {enabled: boolean, name: string | null,state?:string,last_outcome?:string|null}}
export type Greeting = {channel_id: string, text: string, default: boolean, placeholder: string, preview: string, limit: number,
  updated_at: string | null, author: string | null, revision?: string}

const ERRORS: Record<string, string> = {
  get network(){return uiText("Нет связи с Telegram. Проверьте интернет на компьютере стенда.")},
  get conflict(){return uiText("Обновления этого бота уже получает другой процесс (вебхук или второй стенд).")},
  get rate_limited(){return uiText("Telegram временно ограничил частоту запросов: стенд подождёт и повторит.")},
  get token_rejected(){return uiText("Telegram отклонил токен бота. Проверьте токен в файле окружения стенда.")},
  get refused(){return uiText("Telegram отказал в запросе.")},
  get bad_response(){return uiText("Telegram вернул непонятный ответ.")},
  get channel_unavailable(){return uiText("Канал выключен или удалён.")},
  get outbound_disabled(){return uiText("Отправка в этот канал выключена на сервере.")},
  get no_profile(){return uiText("У профиля канала нет опубликованной версии.")}}

export function runtimeError(code: string | null | undefined): string | null {
  if (!code) return null
  const hook = /^hook_(\d{3})$/.exec(code)
  if (hook) return `${uiText("Стенд не принял обновление от Telegram (код ответа ")}${hook[1]}).`
  return ERRORS[code] ?? (["OperationalError","UnicodeEncodeError"].includes(code)?`${uiText("Внутренняя ошибка стенда (")}${code}).`:`${uiText("Внутренняя ошибка стенда (")}${uiText("не определён")}).` )
}

export function greetingProblem(text: string, saved: string, limit: number): string | null {
  const value = text.trim()
  if (!value) return uiText("Введите текст приветствия.")
  if (value.length > limit) return `${uiText("Не длиннее ")}${limit}${uiText(" символов: сейчас ")}${value.length}.`
  if (value === saved.trim()) return uiText("Текст приветствия не изменился.")
  return null
}

/** The greeting's edit token is independent of wall-clock timestamps. */
export function validGreeting(data: Greeting, channel: string): boolean {
  return Boolean(data && data.channel_id===channel && typeof data.text==='string' &&
    typeof data.preview==='string' && typeof data.default==='boolean' && typeof data.placeholder==='string' &&
    Number.isInteger(data.limit) && data.limit>0 && data.limit<=1000 && validRevision(data.revision))
}
