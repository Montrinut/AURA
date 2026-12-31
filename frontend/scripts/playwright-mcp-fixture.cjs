const { appendFileSync } = require('node:fs')
const path = require('node:path')

const urls = new Set(['https://browser.aura.invalid/form', 'https://partner.aura.invalid/form'])
const form = `<!doctype html>
<meta charset="utf-8">
<title>AURA browser fixture</title>
<h1>AURA browser fixture</h1>
<label for="sample">Fixture input</label>
<input id="sample">
<button id="verify" type="button">Verify fixture</button>
<p role="status" id="result">Fixture pending</p>
<script>
  document.getElementById('verify').addEventListener('click', () => {
    if (document.getElementById('sample').value === 'aura-fixture-value') {
      document.getElementById('result').textContent = 'AURA fixture form verified';
    }
  });
</script>`
const redirect = `<!doctype html><title>Fixture redirect</title>
<script>location.replace('https://unapproved.aura.invalid/form');</script>`
const configured = new WeakSet()

exports.default = async function configureFixturePage({ page }) {
  const target = process.env.AURA_MCP_FIXTURE_URL
  if (!urls.has(target)) throw new Error('Unknown AURA browser fixture')
  const context = page.context()
  if (configured.has(context)) return

  // All accepted responses originate here. There is no route.continue() path.
  const redirectUrl = new URL('/redirect', target).href
  await context.route('**/*', async route => {
    const request = route.request()
    if (request.method() !== 'GET' || !request.isNavigationRequest() ||
        (request.url() !== target && request.url() !== redirectUrl)) {
      if (request.isNavigationRequest()) {
        appendFileSync(path.join(process.cwd(), 'blocked-navigation.log'), 'blocked\n')
      }
      await route.abort('blockedbyclient')
      return
    }
    await route.fulfill({
      contentType: 'text/html; charset=utf-8',
      body: request.url() === target ? form : redirect,
    })
  })
  await context.routeWebSocket('**/*', socket => socket.close())
  configured.add(context)
}
