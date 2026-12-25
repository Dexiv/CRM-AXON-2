import {describe, it, expect, vi, afterEach} from 'vitest'
import * as client from './api'
import {api, ApiError, explain, abortPending, setOrganization} from './api'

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

  it('shows the server explanation of a code the page does not know', async () => {
    vi.stubGlobal('fetch', reply(409, {error: 'last_admin', detail: 'Нельзя: в организации не останется администратора.'}))
    const error = await api('/api/x').catch((e: ApiError) => e) as ApiError
    expect(error.code).toBe('last_admin')
    expect(error.message).toBe('Нельзя: в организации не останется администратора.')
  })

  it('returns the payload on success', async () => {
    vi.stubGlobal('fetch', reply(200, {ok: true}))
    expect(await api<{ok: boolean}>('/api/x')).toEqual({ok: true})
  })
})

describe('organization scope', () => {
  it('points the API root at the chosen organization', () => {
    setOrganization('steppe-hostel')
    expect(client.root).toBe('/api/steppe-hostel')
    setOrganization('nomad-lab')
    expect(client.root).toBe('/api/nomad-lab')
  })

  it('cancels requests still in flight when the organization changes', async () => {
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => new Promise((_, reject) => {
      init.signal!.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')))
    })))
    const pending = api('/api/slow').catch((e: Error) => e)
    abortPending()
    const error = await pending as Error
    expect(error.name).toBe('AbortError')
  })

  it('lets new requests run after a cancellation', async () => {
    abortPending()
    vi.stubGlobal('fetch', reply(200, {ok: true}))
    expect(await api<{ok: boolean}>('/api/x')).toEqual({ok: true})
  })
})
