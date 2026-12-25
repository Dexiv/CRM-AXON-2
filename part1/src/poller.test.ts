import {describe, it, expect, vi, beforeEach, afterEach} from 'vitest'
import {startPolling} from './poller'

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

const later = () => { let done!: () => void; const promise = new Promise<void>(r => { done = r }); return {promise, done} }

describe('startPolling', () => {
  it('runs the task on every interval', async () => {
    const task = vi.fn(async () => {})
    const poller = startPolling({interval: 2000, task, hidden: () => false})
    await vi.advanceTimersByTimeAsync(2000)
    await vi.advanceTimersByTimeAsync(2000)
    expect(task).toHaveBeenCalledTimes(2)
    poller.stop()
  })
  it('never overlaps a slow request: the next round waits for the previous one', async () => {
    const slow = later()
    const task = vi.fn(() => slow.promise)
    const poller = startPolling({interval: 1000, task, hidden: () => false})
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).toHaveBeenCalledTimes(1)
    slow.done()
    await vi.advanceTimersByTimeAsync(1000)
    expect(task).toHaveBeenCalledTimes(2)
    poller.stop()
  })
  it('pauses while the page is hidden', async () => {
    let hidden = true
    const task = vi.fn(async () => {})
    const poller = startPolling({interval: 1000, task, hidden: () => hidden})
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).not.toHaveBeenCalled()
    hidden = false
    poller.now()
    await vi.advanceTimersByTimeAsync(0)
    expect(task).toHaveBeenCalledTimes(1)
    poller.stop()
  })
  it('a refresh asked during a request runs once right after it', async () => {
    const slow = later()
    let calls = 0
    const task = vi.fn(() => { calls++; return calls === 1 ? slow.promise : Promise.resolve() })
    const poller = startPolling({interval: 10000, task, hidden: () => false})
    poller.now(); poller.now(); poller.now()
    await vi.advanceTimersByTimeAsync(0)
    expect(task).toHaveBeenCalledTimes(1)
    slow.done()
    await vi.advanceTimersByTimeAsync(0)
    expect(task).toHaveBeenCalledTimes(2)
    poller.stop()
  })
  it('keeps polling after a failed round and stops for good', async () => {
    const task = vi.fn(async () => { throw Error('сеть') })
    const failed = vi.fn()
    const poller = startPolling({interval: 1000, task, hidden: () => false, failed})
    await vi.advanceTimersByTimeAsync(2000)
    expect(task).toHaveBeenCalledTimes(2)
    expect(failed).toHaveBeenCalledTimes(2)
    poller.stop()
    poller.now()
    await vi.advanceTimersByTimeAsync(5000)
    expect(task).toHaveBeenCalledTimes(2)
  })
})
