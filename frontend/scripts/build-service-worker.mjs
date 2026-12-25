import { createHash } from 'node:crypto'
import { readFile, readdir, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

const dist = fileURLToPath(new URL('../dist/', import.meta.url))
const template = await readFile(new URL('./service-worker.js', import.meta.url), 'utf8')
const entries = [
  { path: '/', file: 'index.html', mime: 'text/html' },
  { path: '/manifest.webmanifest', file: 'manifest.webmanifest', mime: 'application/manifest+json' },
  { path: '/icons/aura-192.png', file: 'icons/aura-192.png', mime: 'image/png' },
  { path: '/icons/aura-512.png', file: 'icons/aura-512.png', mime: 'image/png' },
]

for (const name of (await readdir(join(dist, 'assets'))).sort()) {
  if (!/^[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(js|css|woff2)$/.test(name)) continue
  entries.push({
    path: `/assets/${name}`,
    file: `assets/${name}`,
    mime: name.endsWith('.css') ? 'text/css' : name.endsWith('.woff2') ? 'font/woff2' : 'text/javascript',
  })
}
if (!entries.some(({ mime }) => mime === 'text/javascript')) {
  throw new Error('Missing compiled AURA scripts.')
}
const index = await readFile(join(dist, 'index.html'), 'utf8')
const urls = new Set(entries.map(entry => entry.path))
for (const [, path] of index.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) {
  if (!urls.has(path)) throw new Error(`Missing app shell entry for ${path}.`)
}

const hash = createHash('sha256').update(template)
for (const { path, file, mime } of entries) {
  hash.update(JSON.stringify([path, mime]))
  hash.update(await readFile(join(dist, file)))
}
await writeFile(join(dist, 'sw.js'), template
  .replace('/* CACHE_VERSION */ null', JSON.stringify(hash.digest('hex').slice(0, 20)))
  .replace('/* SHELL_ENTRIES */ []', JSON.stringify(entries.map(({ path, mime }) => [path, mime]))),
)
