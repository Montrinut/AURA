import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test, vi } from 'vitest'
import { ApprovalCard, decisionBody } from './ApprovalsPage'

const approval = {
  id: 'pending-test', task_id: 'task-1', scope_hash: 'a'.repeat(64),
  scope_json: { worker: 'mock', files: ['README.md'], action: 'read', nested: { consent: false } },
  expires_at: '2099-01-01T00:00:00Z',
}

test('displays the complete scope and binds decisions to its exact hash', () => {
  const markup = renderToStaticMarkup(<ApprovalCard approval={approval}
    pending={false} onDecision={vi.fn()} onOpen={vi.fn()} />)
  expect(markup).toContain('README.md')
  expect(markup).toContain('consent')
  expect(markup).toContain('false')
  expect(markup).toContain(approval.scope_hash)
  expect(decisionBody(approval, 'approve')).toEqual({ decision: 'approve', scope_hash: approval.scope_hash })
  expect(decisionBody(approval, 'deny')).toEqual({ decision: 'deny', scope_hash: approval.scope_hash })
})

test('disables both decisions after the shown scope expires', () => {
  const markup = renderToStaticMarkup(<ApprovalCard
    approval={{ ...approval, expires_at: '2000-01-01T00:00:00Z' }} pending={false}
    onDecision={vi.fn()} onOpen={vi.fn()} />)
  expect(markup.match(/disabled=""/g)).toHaveLength(2)
  expect(markup).toContain('คำขอนี้หมดอายุแล้ว')
})
