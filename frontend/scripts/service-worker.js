/* The production build substitutes the version and exact public URLs. */
const version = /* CACHE_VERSION */ null
const entries = /* SHELL_ENTRIES */ []
const prefix = 'aura-shell-'
const cacheName = prefix + version
const origin = self.location.origin
const allowlist = new Map(entries.map(([path, mime]) => [new URL(path, origin).href, mime]))

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const files = await Promise.all([...allowlist].map(async ([url, mime]) => {
      const request = new Request(url, {
        credentials: 'omit', mode: 'same-origin', redirect: 'error', cache: 'reload',
      })
      const response = await fetch(request)
      const contentType = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase()
      const cacheControl = response.headers.get('Cache-Control') ?? ''
      if (
        response.status !== 200 || response.redirected || response.url !== url ||
        contentType !== mime || /\b(private|no-store)\b/i.test(cacheControl)
      ) {
        throw new Error('The AURA app shell response was not cacheable.')
      }
      return [request, response]
    }))
    const cache = await caches.open(cacheName)
    await Promise.all(files.map(([request, response]) => cache.put(request, response)))
  })())
})

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    const stored = await caches.keys()
    await Promise.all(stored.filter(name => name.startsWith(prefix) && name !== cacheName)
      .map(name => caches.delete(name)))
    await self.clients.claim()
  })())
})

self.addEventListener('fetch', event => {
  const { request } = event
  if (
    request.method !== 'GET' || !allowlist.has(request.url) ||
    request.headers.has('Authorization') || request.headers.has('Range')
  ) return
  event.respondWith((async () => {
    const cache = await caches.open(cacheName)
    return (await cache.match(request)) ?? fetch(request)
  })())
})
