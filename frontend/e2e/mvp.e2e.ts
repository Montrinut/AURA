import { expect } from '@playwright/test'
import { test } from './fixtures'

test.beforeEach(async ({ page, aura }) => {
  await page.goto(aura.origin)
  await page.getByLabel('รหัสจับคู่').fill(aura.pairingCode)
  await page.getByRole('button', { name: 'จับคู่', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'แชต', exact: true })).toBeVisible()
})

test('paired Chat persists bilingual messages and assigns a local task', async ({ page }) => {
  await page.getByRole('button', { name: 'สร้างบทสนทนา' }).click()
  await page.getByLabel('ตัวประมวลผล').selectOption('local')
  const composer = page.getByRole('textbox', { name: 'ข้อความ' })
  for (const [message, reply] of [
    ['สวัสดี AURA', 'สวัสดีครับจาก AURA'],
    ['Hello AURA', 'Hello from AURA'],
  ]) {
    await composer.fill(message)
    await page.getByRole('button', { name: 'ส่งข้อความ' }).click()
    await expect(page.getByText(reply, { exact: true })).toBeVisible()
  }
  await page.reload()
  await expect(page.getByText('สวัสดีครับจาก AURA', { exact: true })).toBeVisible()
  await expect(page.getByText('Hello from AURA', { exact: true })).toBeVisible()

  await page.getByLabel('ตัวประมวลผล').selectOption('local')
  await composer.fill('Show system status')
  await page.getByRole('button', { name: 'ส่งข้อความ' }).click()
  await page.getByRole('button', { name: 'ดูงานที่สร้าง' }).click()
  const detail = page.getByRole('region', { name: 'รายละเอียดงาน' })
  await expect(detail.getByRole('heading', { name: 'Show system status' })).toBeVisible()
  await expect(detail.getByText('เสร็จแล้ว', { exact: true })).toBeVisible()
})

test('paired task API hands off to the browser for approval, events, and reload', async ({ page, aura }) => {
  // Chat does not create approval-required jobs. Exercise the existing task
  // API with the browser's session, then complete the workflow in the PWA.
  const api = `${aura.origin}/api/v1`
  const session = await page.request.get(`${api}/auth/session`)
  expect(session.ok()).toBe(true)
  const { csrf_token: csrfToken } = await session.json()
  const goal = 'E2E approval fixture'
  const submit = () => page.request.post(`${api}/tasks`, {
    headers: { 'X-CSRF-Token': csrfToken },
    data: { message: goal, worker: 'mock', idempotency_key: 'playwright-approval', require_approval: true },
  })
  const submitted = await submit()
  expect(submitted.status()).toBe(202)
  const { task_id: taskId } = await submitted.json()

  const tasks = page.getByRole('button', { name: 'งาน Tasks', exact: true })
  await tasks.click()
  await expect(page.getByRole('button', { name: new RegExp(`${goal}.*รออนุมัติ`) })).toBeVisible()
  await page.getByRole('button', { name: 'ดูคำขออนุมัติ' }).click()
  const approval = page.getByRole('article').filter({ hasText: taskId })
  await expect(approval.getByText('ขอบเขตที่ขออนุมัติ')).toBeVisible()
  await approval.getByRole('button', { name: 'อนุมัติขอบเขตนี้' }).click()
  await expect(approval).toHaveCount(0)

  await expect.poll(async () => {
    const current = await page.request.get(`${api}/tasks/${taskId}`)
    return (await current.json()).state
  }).toBe('SUCCEEDED')

  // Replay the first durable event, then close the response early so the
  // browser must resume against the real server with Last-Event-ID.
  const eventUrl = `${api}/tasks/${taskId}/events`
  const persistedEvents = await page.request.get(eventUrl)
  const [firstFrame] = (await persistedEvents.text()).split('\n\n')
  const cursor = /^id: (\d+)\n/.exec(firstFrame)?.[1]
  expect(cursor).toBeDefined()
  await page.route(eventUrl, route => route.fulfill({
    contentType: 'text/event-stream',
    body: `${firstFrame}\n\n`,
  }), { times: 1 })
  const resumed = page.waitForRequest(request =>
    request.url() === eventUrl && request.headers()['last-event-id'] === cursor)

  await page.getByRole('button', { name: 'กลับไปรายการงาน' }).click()
  const taskRow = page.getByRole('button', { name: new RegExp(goal) })
  await taskRow.click()
  const result = page.getByText('Simulated job completed.', { exact: true })
  await resumed
  await expect(result).toBeVisible()
  await expect(page.getByRole('listitem').filter({ hasText: 'กำลังทำงาน' })).toHaveCount(1)
  await expect(page.getByRole('listitem').filter({ hasText: 'ความคืบหน้า 100%' })).toHaveCount(1)

  await page.reload()
  await tasks.click()
  await expect(taskRow).toHaveCount(1)
  await taskRow.click()
  await expect(result).toBeVisible()
  expect((await (await submit()).json()).task_id).toBe(taskId)
})
