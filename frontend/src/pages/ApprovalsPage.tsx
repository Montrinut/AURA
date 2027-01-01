import { useEffect, useState, type ReactNode } from 'react'
import { type AuraApi } from '../api'
import { formatTime, type Approval } from '../components/task-data'
import { Icon } from '../components/icons'
import { Badge, ConfirmDialog } from '../components/ui'
import { checkpointActionLabel, useApprovalDiff } from './CheckpointReview'

export type Decision = 'approve' | 'deny'

export function decisionBody(approval: Approval, decision: Decision) {
  return { scope_hash: approval.scope_hash, decision }
}

/** Known scope keys get a Thai label. Unknown keys always show their raw name. */
const scopeLabels: Record<string, string> = {
  tool: 'เครื่องมือ', action: 'การกระทำ', worker: 'ตัวประมวลผล', files: 'ไฟล์', paths: 'พาธ',
  path: 'พาธ', project: 'โปรเจกต์', project_id: 'โปรเจกต์', workspace: 'เวิร์กสเปซ', task: 'งาน',
  goal: 'เป้าหมาย', mock: 'จำลอง', terminal: 'คำสั่ง Terminal และเวิร์กสเปซ',
  chat_review: 'โครงการและข้อความที่จะส่งให้ผู้ให้บริการ',
  explorer: 'โฟลเดอร์และหน้าต่าง File Explorer',
  workflow: 'โครงการและขั้นตอนเวิร์กโฟลว์',
  checkpoint: 'จุดสำรองและงานต้นทาง',
}

function scopeValue(value: unknown): ReactNode {
  if (value === null || value === undefined) return 'ไม่มี'
  if (typeof value === 'boolean') return value ? 'ใช่' : 'ไม่'
  if (typeof value === 'string' || typeof value === 'number') return String(value)
  if (Array.isArray(value) && value.every(item => ['string', 'number', 'boolean'].includes(typeof item))) {
    return value.length ? value.map(String).join(', ') : 'ว่าง'
  }
  return <span className="mono">{JSON.stringify(value)}</span>
}

function explorerAction(value: unknown): ReactNode {
  if (value === 'open_downloads') return 'เปิด Downloads'
  if (value === 'minimize_downloads') return 'ย่อหน้าต่าง Downloads'
  return scopeValue(value)
}

export function ApprovalCard({ api, approval, pending, onDecision, onOpen }: {
  api?: AuraApi
  approval: Approval
  pending: boolean
  onDecision: (approval: Approval, decision: Decision) => Promise<void>
  onOpen: (id: string) => void
}) {
  const [now, setNow] = useState(() => Date.now())
  const [confirming, setConfirming] = useState<Decision | null>(null)
  const expired = Date.parse(approval.expires_at) <= now
  const { ref, diff, readError } = useApprovalDiff(api, approval.scope_json.checkpoint, approval.task_id)
  const cannotApprove = expired || Boolean(ref && !diff)
  useEffect(() => {
    if (expired) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [expired, approval.expires_at])
  const approving = confirming === 'approve'

  return <article className={`ap${expired ? ' dead' : ''}`} aria-label="คำขออนุมัติ">
    <header>
      <h2>คำขออนุมัติ</h2>
      {expired ? <Badge tone="off" icon="clock">หมดอายุ</Badge> : <Badge tone="need" icon="clock">รอคุณตัดสินใจ</Badge>}
    </header>
    <div>
      <dl className="kv">
        <dt>รหัสงาน</dt><dd className="mono">{approval.task_id}</dd>
        <dt>หมดอายุ</dt><dd>{formatTime(approval.expires_at)}</dd>
        <dt>แฮชขอบเขต</dt><dd><code>{approval.scope_hash}</code></dd>
      </dl>
      <div>
        <h3>ขอบเขตที่ขออนุมัติ</h3>
        <dl className="scope">
          {Object.entries(approval.scope_json).map(([key, value]) => <div key={key}>
            <dt>{scopeLabels[key] ?? key}</dt><dd>{
              key === 'action' && approval.scope_json.tool === 'explorer'
                ? explorerAction(value) : key === 'action' && value === 'propose_edit'
                  ? 'เสนอแก้ไขในสำเนา' : key === 'action' && ref
                    ? checkpointActionLabel(value) ?? scopeValue(value) : scopeValue(value)
            }</dd>
          </div>)}
        </dl>
        <details open><summary>JSON ขอบเขตแบบเต็ม</summary>
          <pre>{JSON.stringify(approval.scope_json, null, 2)}</pre></details>
        {ref && <div>
          <h3>Diff ที่ขออนุมัติ</h3>
          {diff ? <pre aria-label="Diff ที่ขออนุมัติ">{diff}</pre>
            : <p role="status">{readError ? 'โหลด diff ไม่สำเร็จ' : 'กำลังโหลด diff…'}</p>}
          <button className="link" onClick={() => onOpen(ref.origin_task_id)}>ดูข้อเสนอต้นทาง</button>
        </div>}
      </div>
      {expired && <p role="status" className="muted">คำขอนี้หมดอายุแล้ว</p>}
      <div className="acts">
        <button className="btn go" disabled={pending || cannotApprove} onClick={() => setConfirming('approve')}>
          <Icon name="check" />อนุมัติขอบเขตนี้
        </button>
        <button className="btn bad" disabled={pending || expired} onClick={() => setConfirming('deny')}>ปฏิเสธ</button>
        <button className="link" onClick={() => onOpen(approval.task_id)}>ดูงานนี้</button>
      </div>
    </div>
    {confirming && <ConfirmDialog
      title={approving ? 'ยืนยันการอนุมัติ' : 'ยืนยันการปฏิเสธ'}
      tone={approving ? 'fill' : 'bad'}
      confirmLabel={approving ? 'ยืนยันอนุมัติ' : 'ยืนยันปฏิเสธ'}
      cancelLabel="ยังไม่สั่ง ย้อนกลับ"
      busy={pending}
      confirmDisabled={approving ? cannotApprove : expired}
      onCancel={() => setConfirming(null)}
      onConfirm={() => {
        void onDecision(approval, confirming).finally(() => setConfirming(null))
      }}>
      <p className="muted">
        {approving ? 'งานจะเริ่มทำตามขอบเขตที่แสดงอยู่เท่านั้น' : 'งานนี้จะไม่ถูกดำเนินการ'}
      </p>
      <p className="dim mono" style={{ marginTop: 10 }}>{approval.scope_hash.slice(0, 16)}…</p>
      {expired && <p role="alert" className="muted">คำขอนี้หมดอายุแล้ว ยังไม่ได้สั่ง</p>}
    </ConfirmDialog>}
  </article>
}
