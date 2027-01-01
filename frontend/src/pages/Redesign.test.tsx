import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test, vi } from 'vitest'
import { stateLabels, stateStyle } from '../components/task-data'
import { Bar } from '../components/ui'
import { ApprovalCard } from './ApprovalsPage'
import { RouteDetails } from './RouteDetails'

test('route details present deferred host limits and a distinct approval state', () => {
  const deferred = renderToStaticMarkup(<RouteDetails route={{
    worker: 'ollama', status: 'deferred', reasons: ['Insufficient RAM headroom.'],
  }} />)
  expect(deferred).toContain('พักงานไว้ · Ollama')
  expect(deferred).toContain('RAM เหลือน้อยกว่าเกณฑ์')
  const approval = renderToStaticMarkup(<RouteDetails route={{
    worker: 'codex', status: 'approval_required', reasons: ['An approved scope is required by policy.'],
  }} />)
  expect(approval).toContain('รออนุมัติขอบเขต · Codex CLI')
  expect(approval).toContain('ต้องอนุมัติขอบเขตก่อนเริ่มงาน')
})

test('every known task state has a style and only approval waits for the user', () => {
  for (const state of Object.keys(stateLabels)) {
    expect(stateStyle(state).group, state).toBeDefined()
  }
  expect(stateStyle('WAITING_APPROVAL')).toMatchObject({ tone: 'need', group: 'need' })
  expect(Object.keys(stateLabels).filter(state => stateStyle(state).group === 'need')).toEqual(['WAITING_APPROVAL'])
  expect(stateStyle('SUCCEEDED').group).toBe('done')
  // An unrecognised state is neither hidden nor reported as finished.
  expect(stateStyle('FUTURE_STATE')).toMatchObject({ tone: 'off', group: 'active' })
})

test('an unknown reading is a striped placeholder, never a zero meter', () => {
  expect(renderToStaticMarkup(<Bar value={null} label="GPU" />)).toBe('<div class="bar na" aria-hidden="true"></div>')
  const known = renderToStaticMarkup(<Bar value={0} label="GPU" />)
  expect(known).toContain('role="meter"')
  expect(known).toContain('aria-valuenow="0"')
})

test('approval scope labels known keys in Thai and keeps unknown keys raw', () => {
  const markup = renderToStaticMarkup(<ApprovalCard approval={{
    id: 'a', task_id: 't', scope_hash: 'b'.repeat(64), expires_at: '2099-01-01T00:00:00Z',
    scope_json: { tool: 'mock_worker', future_flag: true, nested: { a: 1 } },
  }} pending={false} onDecision={vi.fn()} onOpen={vi.fn()} />)
  expect(markup).toContain('เครื่องมือ')
  expect(markup).toContain('future_flag')
  expect(markup).toContain('nested')
  expect(markup.match(/<code/g)).toHaveLength(1)
})

test('a decision needs a second step: no confirmation or request exists on first render', () => {
  const onDecision = vi.fn()
  const markup = renderToStaticMarkup(<ApprovalCard approval={{
    id: 'a', task_id: 't', scope_hash: 'c'.repeat(64), expires_at: '2099-01-01T00:00:00Z', scope_json: {},
  }} pending={false} onDecision={onDecision} onOpen={vi.fn()} />)
  expect(markup).not.toContain('<dialog')
  expect(markup).not.toContain('ยืนยันอนุมัติ')
  expect(onDecision).not.toHaveBeenCalled()
})
