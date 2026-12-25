/** «Каналы» → Telegram bot: the runtime status codes of the stand (telegram_poll.py, channel_loop.py) and the greeting. */
export type LoopStatus = {running: boolean, last_run_at: string | null, last_error: string, greetings: number, processed: number, delivered: number}
export type PollStatus = {running: boolean, bot: string, last_poll_at: string | null, last_error: string, forwarded: number, skipped: number}
export type Runtime = {channel_id: string, running: boolean, loop: LoopStatus | null, telegram: PollStatus | null,
  model: {enabled: boolean, name: string | null}}
export type Greeting = {channel_id: string, text: string, default: boolean, placeholder: string, preview: string, limit: number,
  updated_at: string | null, author: string | null}

const ERRORS: Record<string, string> = {
  network: 'Нет связи с Telegram. Проверьте интернет на компьютере стенда.',
  conflict: 'Обновления этого бота уже получает другой процесс (вебхук или второй стенд).',
  rate_limited: 'Telegram временно ограничил частоту запросов: стенд подождёт и повторит.',
  token_rejected: 'Telegram отклонил токен бота. Проверьте токен в файле окружения стенда.',
  refused: 'Telegram отказал в запросе.',
  bad_response: 'Telegram вернул непонятный ответ.',
  channel_unavailable: 'Канал выключен или удалён.',
  outbound_disabled: 'Отправка в этот канал выключена на сервере.',
  no_profile: 'У профиля канала нет опубликованной версии.'}

export function runtimeError(code: string | null | undefined): string | null {
  if (!code) return null
  const hook = /^hook_(\d{3})$/.exec(code)
  if (hook) return `Стенд не принял обновление от Telegram (код ответа ${hook[1]}).`
  return ERRORS[code] ?? `Внутренняя ошибка стенда (${code}).`
}

export function greetingProblem(text: string, saved: string, limit: number): string | null {
  const value = text.trim()
  if (!value) return 'Введите текст приветствия.'
  if (value.length > limit) return `Не длиннее ${limit} символов: сейчас ${value.length}.`
  if (value === saved.trim()) return 'Текст приветствия не изменился.'
  return null
}

/** The greeting API has no revision: a newer record than the loaded one means someone else saved meanwhile. */
export const staleGreeting = (loaded: {updated_at: string | null}, now: {updated_at: string | null}) => loaded.updated_at !== now.updated_at
