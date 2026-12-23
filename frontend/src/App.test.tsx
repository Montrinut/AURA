import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test, vi } from 'vitest'
import App, { PairingForm, WorkspaceShell } from './App'

test('checks the session before rendering the pairing form or workspace', () => {
  const markup = renderToStaticMarkup(<App />)

  expect(markup).toContain('กำลังตรวจสอบเซสชัน')
  expect(markup).toContain('โหมดมืด')
  expect(markup).toContain('data-theme="light"')
  expect(markup).not.toContain('id="pair-code"')
  expect(markup).not.toContain('<nav')
})

test('pairs with a labelled code field and announces a session error', () => {
  const markup = renderToStaticMarkup(
    <PairingForm error="เซสชันหมดอายุแล้ว" pending={false} onPair={vi.fn()} />,
  )

  expect(markup).toContain('for="pair-code"')
  expect(markup).toMatch(/autocomplete="one-time-code"/i)
  expect(markup).toContain('type="password"')
  expect(markup).toContain('role="alert"')
  expect(markup).toContain('เซสชันหมดอายุแล้ว')
})

test('renders four destinations with the active section and logout control', () => {
  const markup = renderToStaticMarkup(
    <WorkspaceShell section="settings" onSection={vi.fn()} onLogout={vi.fn()} pending={false} error="" />,
  )

  expect(markup).toContain('<nav')
  for (const label of ['Chat', 'Tasks', 'Resources', 'Settings']) {
    expect(markup).toContain(`lang="en">${label}</span>`)
  }
  expect(markup.match(/aria-current="page"/g)).toHaveLength(1)
  expect(markup).toMatch(/aria-current="page">ตั้งค่า/)
  expect(markup).toContain('ออกจากระบบ')
})
