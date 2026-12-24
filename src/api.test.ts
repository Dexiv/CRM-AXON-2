import {describe, it, expect, vi, afterEach} from 'vitest'
import {api, ApiError, explain} from './api'

function reply(status: number, body: object) {
  return vi.fn(async () => new Response(JSON.stringify(body), {status, headers: {'content-type': 'application/json'}}))
}

afterEach(() => { vi.unstubAllGlobals() })

describe('api errors', () => {
  it('carries the server error code next to the human message', async () => {
    vi.stubGlobal('fetch', reply(409, {error: 'stale_draft'}))
    const error = await api('/api/x').catch((e: ApiError) => e) as ApiError
    expect(error).toBeInstanceOf(ApiError)
    expect(error.code).toBe('stale_draft')
    expect(error.message).toBe(explain.stale_draft)
  })

  it('keeps the detail of a profile error', async () => {
    vi.stubGlobal('fetch', reply(400, {error: 'invalid_profile', detail: 'scenarios[1].name'}))
    const error = await api('/api/x').catch((e: ApiError) => e) as ApiError
    expect(error.code).toBe('invalid_profile')
    expect(error.detail).toBe('scenarios[1].name')
  })

  it('returns the payload on success', async () => {
    vi.stubGlobal('fetch', reply(200, {ok: true}))
    expect(await api<{ok: boolean}>('/api/x')).toEqual({ok: true})
  })
})
