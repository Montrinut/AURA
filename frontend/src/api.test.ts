import { expect, test, vi } from 'vitest'
import { AuraApi } from './api'

function session(csrf: string) {
  return Response.json({ csrf_token: csrf })
}

test('pairing exchanges the host code and authenticated mutations include CSRF', async () => {
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(session('synthetic-csrf'))
    .mockResolvedValueOnce(Response.json({ id: 'task-1' }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  const api = new AuraApi(vi.fn(), fetcher)

  await api.pair('synthetic-code')
  expect(fetcher).toHaveBeenNthCalledWith(1, '/api/v1/auth/pair', expect.objectContaining({
    method: 'POST',
    credentials: 'same-origin',
    redirect: 'error',
    body: '{"code":"synthetic-code"}',
  }))
  const pairingHeaders = new Headers(fetcher.mock.calls[0][1]?.headers)
  expect(pairingHeaders.get('Content-Type')).toBe('application/json')
  expect(pairingHeaders.has('X-CSRF-Token')).toBe(false)

  await expect(api.mutate<{ id: string }>('POST', '/tasks', { prompt: 'fixture' }))
    .resolves.toEqual({ id: 'task-1' })
  await api.logout()
  const [, mutation, logout] = fetcher.mock.calls
  expect(new Headers(mutation[1]?.headers).get('X-CSRF-Token')).toBe('synthetic-csrf')
  expect(new Headers(logout[1]?.headers).get('X-CSRF-Token')).toBe('synthetic-csrf')
  expect(logout[0]).toBe('/api/v1/auth/logout')
  await expect(api.mutate('POST', '/tasks')).rejects.toMatchObject({ status: 401 })
  expect(fetcher).toHaveBeenCalledTimes(3)
})

test('restores the CSRF token after a reload and clears it on session expiry', async () => {
  const expire = vi.fn()
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(session('restored-csrf'))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
  const api = new AuraApi(expire, fetcher)

  await api.restoreSession()
  const [url, request] = fetcher.mock.calls[0]
  expect(url).toBe('/api/v1/auth/session')
  expect(request).toMatchObject({ method: 'GET', cache: 'no-store' })
  expect(new Headers(request?.headers).has('X-CSRF-Token')).toBe(false)

  await expect(api.mutate('POST', '/tasks')).rejects.toMatchObject({ status: 401 })
  expect(new Headers(fetcher.mock.calls[1][1]?.headers).get('X-CSRF-Token')).toBe('restored-csrf')
  expect(expire).toHaveBeenCalledTimes(1)
  await expect(api.mutate('POST', '/tasks')).rejects.toMatchObject({ status: 401 })
  expect(fetcher).toHaveBeenCalledTimes(2)
})

test('an expired pairing code or an initially absent cookie does not emit session expiry', async () => {
  const expire = vi.fn()
  const fetcher = vi.fn<typeof fetch>().mockImplementation(async () => new Response(null, { status: 401 }))
  const api = new AuraApi(expire, fetcher)

  await expect(api.restoreSession()).rejects.toMatchObject({ status: 401 })
  await expect(api.pair('expired-code')).rejects.toMatchObject({ status: 401 })
  expect(expire).not.toHaveBeenCalled()
})

test('ignores a stale 401 after a new pairing', async () => {
  let finishOldRequest!: (response: Response) => void
  const expire = vi.fn()
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(session('old-token'))
    .mockImplementationOnce(() => new Promise(resolve => { finishOldRequest = resolve }))
    .mockResolvedValueOnce(session('new-token'))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  const api = new AuraApi(expire, fetcher)
  await api.restoreSession()
  const oldRequest = api.get('/tasks')
  await api.pair('new-code')
  finishOldRequest(new Response(null, { status: 401 }))
  await expect(oldRequest).rejects.toMatchObject({ status: 401 })
  expect(expire).not.toHaveBeenCalled()
  await api.logout()
  expect(new Headers(fetcher.mock.calls[3][1]?.headers).get('X-CSRF-Token')).toBe('new-token')
})

test('rejects an API path outside the prefix and a malformed session payload', async () => {
  const fetcher = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json({ csrf_token: '' }))
  const api = new AuraApi(vi.fn(), fetcher)
  await expect(api.get('/../../unscoped')).rejects.toThrow(TypeError)
  expect(fetcher).not.toHaveBeenCalled()
  await expect(api.restoreSession()).rejects.toThrow('Invalid AURA session response.')
})
