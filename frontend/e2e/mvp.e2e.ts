import { expect } from '@playwright/test'
import { readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { test } from './fixtures'

test.beforeEach(async ({ page, aura }) => {
  await page.goto(aura.origin)
  await page.getByLabel('รหัสจับคู่').fill(aura.pairingCode)
  await page.getByRole('button', { name: 'จับคู่', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'แชต', exact: true })).toBeVisible()
})

for (const valid of [true, false]) {
  test(`PWA checkpoint ${valid ? 'verifies, rejects drift, applies and rolls back' : 'blocks apply after a failed test'}`, async ({ page, aura }) => {
    test.setTimeout(90_000)
    const tasks = page.getByRole('button', { name: 'งาน Tasks', exact: true })
    const goal = valid ? 'E2E valid edit proposal' : 'E2E invalid edit proposal'
    const source = join(aura.checkpointProject, valid ? 'good.py' : 'bad.py')
    const sibling = join(aura.checkpointProject, 'untouched.txt')
    const review = page.getByRole('region', { name: 'ตรวจข้อเสนอแก้ไข' })
    const hashes: string[] = []

    async function openProposal() {
      await tasks.click()
      await page.getByRole('button').filter({ hasText: goal }).click()
      await expect(review).toBeVisible()
    }

    async function requestApproval(label: string, diff: string) {
      await review.getByRole('button', { name: label }).click()
      const approval = page.getByRole('article', { name: 'คำขออนุมัติ' })
      await expect(approval.getByLabel('Diff ที่ขออนุมัติ')).toContainText(diff)
      hashes.push((await approval.locator('code').textContent())!)
    }

    async function approve() {
      await page.getByRole('button', { name: 'อนุมัติขอบเขตนี้' }).click()
      await page.getByRole('dialog').getByRole('button', { name: 'ยืนยันอนุมัติ' }).click()
      await expect(page.getByRole('article', { name: 'คำขออนุมัติ' })).toHaveCount(0)
      await openProposal()
    }

    await openProposal()
    await expect(review.getByRole('button', { name: 'ขออนุมัติให้ใช้ diff' })).toBeDisabled()
    const change = valid ? '+value = 2' : '+value = ('
    await requestApproval('ขออนุมัติให้ตรวจไฟล์', change)
    expect(await readFile(source, 'utf8')).toBe('value = 1\n')
    await approve()

    if (!valid) {
      await expect(review.getByRole('button', { name: 'ตรวจไฟล์ในสำเนา · ล้มเหลว' })).toBeVisible()
      await expect(review.getByRole('button', { name: 'ขออนุมัติให้ใช้ diff' })).toBeDisabled()
      expect(await readFile(source, 'utf8')).toBe('value = 1\n')
      await review.getByRole('button', { name: 'ตรวจไฟล์ในสำเนา · ล้มเหลว' }).click()
      await page.getByText('ข้อมูลผลลัพธ์', { exact: true }).click()
      await expect(page.getByText(/bad\.py: validation failed/)).toBeVisible()
      return
    }

    await expect(review.getByText('ผลตรวจบนสำเนาผ่าน')).toBeVisible()
    await requestApproval('ขออนุมัติให้ใช้ diff', change)
    expect(await readFile(source, 'utf8')).toBe('value = 1\n')
    await writeFile(source, 'value = 99\n')
    await approve()
    await expect(review.getByRole('button', { name: 'นำ diff ไปใช้ · ล้มเหลว' })).toBeVisible()
    expect(await readFile(source, 'utf8')).toBe('value = 99\n')

    await writeFile(source, 'value = 1\n')
    await requestApproval('ขออนุมัติให้ใช้ diff', change)
    await approve()
    await expect(review.getByText('นำไปใช้แล้ว')).toBeVisible()
    expect(await readFile(source, 'utf8')).toBe('value = 2\n')

    await requestApproval('ขออนุมัติให้ย้อนการแก้ไข', '+value = 1')
    expect(await readFile(source, 'utf8')).toBe('value = 2\n')
    await approve()
    await expect(review.getByText('ย้อนการแก้ไขแล้ว')).toBeVisible()
    expect(await readFile(source, 'utf8')).toBe('value = 1\n')
    expect(await readFile(sibling, 'utf8')).toBe('Keep this file\n')
    expect(new Set(hashes).size).toBe(4)
  })
}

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
  // The outcome appears in the chat itself, without opening the task.
  const reply = page.getByRole('listitem').filter({ hasText: 'ส่งงานเข้าคิว' }).or(
    page.getByRole('listitem').filter({ hasText: 'queued' }))
  await expect(reply.getByRole('meter', { name: 'CPU' })).toBeVisible()
  await expect(reply.getByRole('meter', { name: 'RAM' })).toBeVisible()
  await reply.getByRole('button', { name: 'ดูรายละเอียดงาน' }).click()
  const detail = page.getByRole('region', { name: 'รายละเอียดงาน' })
  await expect(detail.getByRole('heading', { name: 'Show system status' })).toBeVisible()
  await expect(detail.getByText('เสร็จแล้ว', { exact: true })).toBeVisible()
})

for (const fail of [false, true]) {
  test(`PWA shows verified workflow progress ${fail ? 'and stops after a failed check' : 'through completion'}`, async ({ page }) => {
    const project = '28a70f11-207c-42e2-8bec-b40a8154ca31'
    const middle = fail ? 'then read buttons in Downloads, ' : ''
    const goal = `Check system status, ${middle}then list files in project ${project}`
    await page.getByRole('button', { name: 'สร้างบทสนทนา' }).click()
    await page.getByRole('textbox', { name: 'ข้อความ' }).fill(goal)
    await page.getByRole('button', { name: 'ส่งข้อความ' }).click()
    await page.getByRole('button', { name: 'ดูรายละเอียดงาน' }).click()
    const steps = page.getByRole('region', { name: 'แผนเวิร์กโฟลว์' }).getByRole('listitem')
    await expect(steps).toHaveCount(fail ? 3 : 2)
    await expect(steps.nth(0)).toContainText('ยืนยันผลแล้ว')
    await expect(steps.nth(1)).toContainText('รอขั้น 1')
    if (fail) {
      await expect(steps.nth(1)).toContainText('ตรวจผลไม่ผ่าน')
      await expect(steps.nth(2)).toContainText('ไม่ได้เริ่ม')
    } else {
      await expect(steps.nth(1)).toContainText('ยืนยันผลแล้ว')
      await expect(steps.nth(1)).toContainText('1 รายการ')
    }
    await page.reload()
    await page.getByRole('button', { name: 'งาน Tasks', exact: true }).click()
    await page.getByRole('button').filter({ hasText: goal }).click()
    await expect(steps.nth(fail ? 2 : 1)).toContainText(fail ? 'ไม่ได้เริ่ม' : 'ยืนยันผลแล้ว')
  })
}

test('Tasks submits work for approval and preserves the result after reload', async ({ page, aura }) => {
  const api = `${aura.origin}/api/v1`
  const goal = 'E2E approval fixture'
  const tasks = page.getByRole('button', { name: 'งาน Tasks', exact: true })
  await tasks.click()

  const submit = page.getByRole('button', { name: 'ส่งงานเพื่อขออนุมัติ' })
  await expect(submit).toBeDisabled()
  await page.getByRole('textbox', { name: 'เป้าหมายงาน' }).fill(goal)
  const created = page.waitForResponse(response =>
    response.url() === `${api}/tasks` && response.request().method() === 'POST')
  await submit.click()
  const submitted = await created
  expect(submitted.status()).toBe(202)
  const { task_id: taskId } = await submitted.json()

  const detail = page.getByRole('region', { name: 'รายละเอียดงาน' })
  await expect(detail.getByRole('heading', { name: goal })).toBeVisible()
  await expect(detail.getByText('รออนุมัติ', { exact: true })).toBeVisible()
  const waiting = await (await page.request.get(`${api}/tasks/${taskId}`)).json()
  expect(waiting).toMatchObject({ state: 'WAITING_APPROVAL', result: null })
  await expect(page.getByRole('listitem').filter({ hasText: 'กำลังทำงาน' })).toHaveCount(0)

  await page.getByRole('button', { name: 'กลับไปรายการงาน' }).click()
  await page.getByRole('button', { name: 'ดูคำขออนุมัติ' }).click()
  const approval = page.getByRole('article').filter({ hasText: taskId })
  await expect(approval.getByText('ขอบเขตที่ขออนุมัติ')).toBeVisible()
  const scopeHash = await approval.locator('code').textContent()
  expect(scopeHash).toMatch(/^[0-9a-f]{64}$/)
  // A first tap only opens the confirmation. Backing out must not send a decision.
  let decisionRequests = 0
  page.on('request', request => {
    if (request.url().endsWith('/decision') && request.method() === 'POST') decisionRequests += 1
  })
  await approval.getByRole('button', { name: 'อนุมัติขอบเขตนี้' }).click()
  const confirmation = page.getByRole('dialog')
  await expect(confirmation.getByRole('heading', { name: 'ยืนยันการอนุมัติ' })).toBeVisible()
  await confirmation.getByRole('button', { name: 'ย้อนกลับ' }).click()
  await expect(confirmation).toHaveCount(0)
  await expect(approval).toHaveCount(1)
  expect(decisionRequests).toBe(0)

  const decision = page.waitForResponse(response =>
    response.url().endsWith('/decision') && response.request().method() === 'POST')
  await approval.getByRole('button', { name: 'อนุมัติขอบเขตนี้' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'ยืนยันอนุมัติ' }).click()
  const decided = await decision
  expect(decided.ok()).toBe(true)
  expect(decided.request().postDataJSON()).toEqual({ decision: 'approve', scope_hash: scopeHash })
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
})

test('retrying after a lost submission response opens the existing task', async ({ page, aura }) => {
  const endpoint = `${aura.origin}/api/v1/tasks`
  let firstTaskId: string | undefined
  await page.route(endpoint, async route => {
    const response = await route.fetch()
    expect(response.status()).toBe(202)
    firstTaskId = (await response.json()).task_id
    await route.abort('connectionreset')
  }, { times: 1 })

  const tasks = page.getByRole('button', { name: 'งาน Tasks', exact: true })
  await tasks.click()
  const goal = 'Retry approval fixture'
  const input = page.getByRole('textbox', { name: 'เป้าหมายงาน' })
  const submit = page.getByRole('button', { name: 'ส่งงานเพื่อขออนุมัติ' })
  await input.fill(goal)
  await submit.click()
  await expect(page.getByRole('alert')).toHaveText('ส่งงานไม่สำเร็จ กรุณาลองอีกครั้ง')
  await expect(input).toHaveValue(goal)
  expect(firstTaskId).toBeDefined()

  const retried = page.waitForResponse(response =>
    response.url() === endpoint && response.request().method() === 'POST' && response.status() === 202)
  await submit.click()
  expect(await (await retried).json()).toEqual({ task_id: firstTaskId })
  await expect(page.getByRole('heading', { name: goal })).toBeVisible()
  await page.getByRole('button', { name: 'กลับไปรายการงาน' }).click()
  await expect(page.getByRole('button', { name: new RegExp(goal) })).toHaveCount(1)
})

test('the theme chosen in the app persists and wins over the device theme', async ({ page }) => {
  await page.emulateMedia({ colorScheme: 'light' })
  await page.reload()
  const root = page.locator('html')
  await expect(root).toHaveAttribute('data-theme', 'light')
  await page.getByRole('button', { name: 'โหมดมืด' }).click()
  await expect(root).toHaveAttribute('data-theme', 'dark')
  await page.reload()
  await expect(root).toHaveAttribute('data-theme', 'dark')
  await expect(page.getByRole('button', { name: 'โหมดมืด' })).toHaveAttribute('aria-pressed', 'true')
})

test('reduced motion turns every animation and transition off', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.reload()
  const running = await page.evaluate(() => document.getAnimations().filter(a => a.playState === 'running').length)
  expect(running).toBe(0)
})
