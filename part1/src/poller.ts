/** Polling without overlap: the next round is scheduled only after the previous one finished, rounds are skipped
 *  while the page is hidden, and a refresh asked during a round runs once right after it. No SSE or WebSocket
 *  exists in AXON, so «Диалоги» reads by polling. */
export type PollOptions = {interval: number, task: () => Promise<void>, hidden: () => boolean, failed?: (e: unknown) => void}
export type Poller = {stop: () => void, now: () => void}

export function startPolling({interval, task, hidden, failed}: PollOptions): Poller {
  let timer: ReturnType<typeof setTimeout> | undefined
  let running = false
  let again = false
  let stopped = false

  function schedule() {
    clearTimeout(timer)
    if (!stopped) timer = setTimeout(round, interval)
  }
  async function round() {
    if (stopped) return
    if (running) { again = true; return }
    if (hidden()) { schedule(); return }
    running = true
    clearTimeout(timer)
    try { await task() } catch (e) { failed?.(e) } finally { running = false }
    if (again && !stopped) { again = false; void round(); return }
    schedule()
  }
  schedule()
  return {stop: () => { stopped = true; clearTimeout(timer) }, now: () => { void round() }}
}
