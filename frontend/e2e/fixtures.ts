import { test as base } from '@playwright/test'
import { spawn } from 'node:child_process'
import { access, mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'

const backend = fileURLToPath(new URL('../../backend/', import.meta.url))
const serverScript = fileURLToPath(new URL('./serve_fixture.py', import.meta.url))
const appShell = fileURLToPath(new URL('../dist/index.html', import.meta.url))

interface AuraFixture {
  origin: string
  pairingCode: string
  checkpointProject: string
}

export const test = base.extend<{ aura: AuraFixture }>({
  aura: async ({}, use) => {
    await access(appShell).catch(() => {
      throw new Error('Build the AURA app shell with npm run build before running Playwright.')
    })
    const scratch = await mkdtemp(join(tmpdir(), 'aura-e2e-'))
    const server = spawn(join(backend, '.venv', 'Scripts', 'python.exe'), [serverScript, scratch], {
      cwd: backend,
      env: { ...process.env, PYTHONPATH: backend },
      stdio: ['ignore', 'pipe', 'pipe'],
      windowsHide: true,
    })
    const stopped = new Promise<void>(resolve => server.once('close', () => resolve()))
    const lines = createInterface({ input: server.stdout })
    let diagnostics = ''
    server.stderr.setEncoding('utf8').on('data', chunk => {
      diagnostics = (diagnostics + chunk).slice(-8000)
    })
    try {
      const ready = await new Promise<{ port: number, pairingCode: string }>((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error('AURA E2E API startup timed out.')), 20_000)
        lines.once('line', line => {
          clearTimeout(timeout)
          try { resolve(JSON.parse(line)) }
          catch { reject(new Error('AURA E2E API returned an invalid startup message.')) }
        })
        server.once('error', error => {
          clearTimeout(timeout)
          reject(error)
        })
        void stopped.then(() => {
          clearTimeout(timeout)
          reject(new Error(`AURA E2E API exited during startup.\n${diagnostics}`))
        })
      })
      await use({ origin: `http://127.0.0.1:${ready.port}`, pairingCode: ready.pairingCode,
        checkpointProject: join(scratch, 'checkpoint-project') })
    } finally {
      lines.close()
      server.kill()
      await stopped
      await rm(scratch, { recursive: true, force: true })
    }
  },
})
