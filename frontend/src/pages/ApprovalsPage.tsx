import { formatTime, type Approval } from '../components/task-data'

export type Decision = 'approve' | 'deny'

export function decisionBody(approval: Approval, decision: Decision) {
  return { scope_hash: approval.scope_hash, decision }
}

export function ApprovalCard({ approval, pending, onDecision, onOpen }: {
  approval: Approval
  pending: boolean
  onDecision: (approval: Approval, decision: Decision) => Promise<void>
  onOpen: (id: string) => void
}) {
  const expired = Date.parse(approval.expires_at) <= Date.now()
  return <article className="panel workspace-panel approval-card">
    <div className="screen-toolbar">
      <h2>คำขออนุมัติ</h2>
      <button className="secondary-button" onClick={() => onOpen(approval.task_id)}>ดูงานนี้</button>
    </div>
    <dl className="scope-metadata">
      <dt>รหัสงาน</dt><dd>{approval.task_id}</dd>
      <dt>หมดอายุ</dt><dd>{formatTime(approval.expires_at)}</dd>
      <dt>แฮชขอบเขต</dt><dd><code>{approval.scope_hash}</code></dd>
    </dl>
    <h3>ขอบเขตที่ขออนุมัติ</h3>
    <pre>{JSON.stringify(approval.scope_json, null, 2)}</pre>
    {expired && <p role="status" className="muted">คำขอนี้หมดอายุแล้ว</p>}
    <div className="approval-actions">
      <button className="secondary-button" disabled={pending || expired}
        onClick={() => void onDecision(approval, 'deny')}>ปฏิเสธ</button>
      <button className="primary-button" disabled={pending || expired}
        onClick={() => void onDecision(approval, 'approve')}>อนุมัติขอบเขตนี้</button>
    </div>
  </article>
}
