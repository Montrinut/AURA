import { runInNewContext } from 'node:vm'
import { expect, test, vi } from 'vitest'
import template from '../scripts/service-worker.js?raw'

const origin = 'https://aura.test'
const entries = [['/', 'text/html'], ['/assets/index-AbcDeFg8.js', 'text/javascript']]
const bundle = entries[1][0]

function setup({ privateFile = false } = {}) {
  const listeners = new Map()
  const stored = new Map()
  const cache = {
    put: vi.fn(async (request, response) => { stored.set(request.url, response) }),
    match: vi.fn(async request => stored.get(request.url)),
  }
  const caches = {
    open: vi.fn(async () => cache),
    keys: vi.fn(async () => ['aura-shell-test', 'aura-shell-old', 'other-cache']),
    delete: vi.fn(async () => true),
  }
  const network = vi.fn(async request => {
    const mime = entries.find(([path]) => request.url === origin + path)?.[1] ?? 'application/json'
    const response = new Response('fixture', { headers: {
      'Content-Type': mime,
      'Cache-Control': privateFile && request.url.endsWith(bundle) ? 'private, no-store' : 'no-cache',
    } })
    Object.defineProperty(response, 'url', { value: request.url })
    return response
  })
  runInNewContext(template.replace('/* CACHE_VERSION */ null', '"test"')
    .replace('/* SHELL_ENTRIES */ []', JSON.stringify(entries)), {
    self: {
      location: { origin },
      addEventListener: (type, listener) => { listeners.set(type, listener) },
      clients: { claim: vi.fn(async () => {}) },
    },
    Request, URL, caches, fetch: network,
  })

  function lifecycle(type) {
    let pending
    listeners.get(type)?.({ waitUntil: promise => { pending = promise } })
    if (!pending) throw new Error('Missing worker lifecycle handler.')
    return pending
  }
  function request(path, init) {
    const respondWith = vi.fn()
    listeners.get('fetch')?.({
      request: new Request(new URL(path, origin), init), respondWith,
    })
    return respondWith.mock.calls[0]?.[0]
  }
  return { cache, caches, network, lifecycle, request }
}

test('can serve the precached shell offline using only credential-free fetches', async () => {
  const worker = setup()
  await worker.lifecycle('install')
  expect(worker.network.mock.calls.map(([request]) => [request.url, request.credentials, request.redirect]))
    .toEqual(entries.map(([path]) => [origin + path, 'omit', 'error']))
  worker.network.mockRejectedValue(new Error('offline'))
  const shell = await worker.request('/')
  expect(await shell?.text()).toBe('fixture')
  expect((await worker.request(bundle))?.status).toBe(200)
  expect(worker.cache.put).toHaveBeenCalledTimes(2)
  await worker.lifecycle('activate')
  expect(worker.caches.delete.mock.calls).toEqual([['aura-shell-old']])
})

test('does not intercept authenticated APIs, SSE, mutations, or unlisted assets', async () => {
  const worker = setup()
  for (const path of [
    '/api/v1/auth/session', '/api/v1/tasks/test/events', '/health',
    '/assets/other-HgfEdCb8.js', bundle + '?different', 'https://other.test' + bundle,
  ]) {
    expect(worker.request(path)).toBeUndefined()
  }
  expect(worker.request('/api/v1/auth/pair', { method: 'POST' })).toBeUndefined()
  expect(worker.request('/', { method: 'POST' })).toBeUndefined()
  expect(worker.request('/', { headers: { Authorization: 'fixture' } })).toBeUndefined()
  expect(worker.cache.put).not.toHaveBeenCalled()
  expect(worker.network).not.toHaveBeenCalled()
})

test('rejects private or no-store responses during precache', async () => {
  const worker = setup({ privateFile: true })
  await expect(worker.lifecycle('install')).rejects.toThrow('response was not cacheable')
  expect(worker.cache.put).not.toHaveBeenCalled()
})
