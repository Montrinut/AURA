import { lstat, readFile, realpath } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const origin = 'http://aura.invalid'
const dist = fileURLToPath(new URL('../dist/', import.meta.url))
const [edge, scratch] = process.argv.slice(2)
process.env.TEMP = scratch
process.env.TMP = scratch

const contentTypes = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript',
  '.css': 'text/css',
  '.woff2': 'font/woff2',
}

let browser
try {
  const { chromium } = await import('playwright')
  browser = await chromium.launch({
    executablePath: edge,
    chromiumSandbox: true,
    timeout: 8000,
  })
  const context = await browser.newContext({ offline: true, serviceWorkers: 'block', acceptDownloads: false })
  await context.routeWebSocket('**/*', socket => socket.close())
  await context.route('**/*', async route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== origin || request.method() !== 'GET' || url.search) {
      await route.abort()
      return
    }
    if (url.pathname === '/api/v1/auth/session') {
      await route.fulfill({ status: 401, json: { detail: 'Offline browser fixture' } })
      return
    }
    const asset = url.pathname === '/' ? 'index.html' : url.pathname.slice(1)
    if (asset !== 'index.html' && !/^assets\/[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8,}\.(?:js|css|woff2)$/.test(asset)) {
      await route.abort()
      return
    }
    try {
      const file = path.resolve(dist, asset)
      const info = await lstat(file)
      if (!info.isFile() || info.nlink !== 1 || info.size > 2 * 1024 * 1024 || await realpath(file) !== file) {
        await route.abort()
        return
      }
      await route.fulfill({ contentType: contentTypes[path.extname(file)], body: await readFile(file) })
    } catch {
      await route.abort()
    }
  })
  const page = await context.newPage()
  await page.goto(origin, { waitUntil: 'domcontentloaded', timeout: 4000 })
  await page.locator('#pair-title').waitFor({ state: 'visible', timeout: 4000 })
  await page.locator('#pair-code[type=password]').waitFor({ state: 'visible', timeout: 2000 })
  console.log(JSON.stringify({ check: 'pairing_form_visible' }))
} catch {
  process.exitCode = 1
} finally {
  await browser?.close()
}
