import { useEffect, useState } from 'react'
import { type AuraApi } from '../api'
import { stateLabels } from '../components/task-data'

const actions = {
  verify_diff: 'ตรวจไฟล์ในสำเนา',
  apply_diff: 'นำ diff ไปใช้',
  rollback_diff: 'ย้อนการแก้ไข',
}

type Action = keyof typeof actions

interface Review {
  id: string
  state: string
  files: string[]
  diff: string
  diff_sha256: string
  verified: boolean
  operations: { id: string; action: Action; state: string }[]
}

export function checkpointActionLabel(value: unknown): string | undefined {
  return typeof value === 'string' && Object.hasOwn(actions, value) ? actions[value as Action] : undefined
}

function useReview(api: AuraApi | undefined, originId: string | null) {
  const [review, setReview] = useState<Review | null>(null)
  const [readError, setReadError] = useState(false)
  useEffect(() => {
    if (!api || !originId) return
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout>
    const url = `/tasks/${encodeURIComponent(originId)}/checkpoint` as const
    async function load() {
      try {
        const data = await api!.get<Review>(url, controller.signal)
        if (!controller.signal.aborted) { setReview(data); setReadError(false) }
      } catch {
        if (!controller.signal.aborted) { setReview(null); setReadError(true) }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void load(), 2000)
      }
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [api, originId])
  return { review, readError }
}

export function checkpointReference(value: unknown): { id: string; origin_task_id: string } | null {
  if (typeof value !== 'object' || value === null || !('id' in value) || !('origin_task_id' in value)) return null
  if (typeof value.id !== 'string' || typeof value.origin_task_id !== 'string') return null
  return { id: value.id, origin_task_id: value.origin_task_id }
}

export function useApprovalDiff(api: AuraApi | undefined, scope: unknown, taskId: string) {
  const ref = checkpointReference(scope)
  const { review, readError } = useReview(api, ref?.origin_task_id ?? null)
  const matched = review?.id === ref?.id && review?.operations.some(operation => operation.id === taskId)
  return { ref, diff: matched ? review?.diff : undefined, readError }
}

export function CheckpointReview({ api, originId, onApprovals, onOpen }: {
  api: AuraApi; originId: string; onApprovals: () => void; onOpen: (taskId: string) => void
}) {
  const { review, readError } = useReview(api, originId)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)

  async function request(action: Action) {
    if (!review) return
    setBusy(true)
    setError(false)
    try {
      await api.mutate('POST', `/tasks/${encodeURIComponent(originId)}/checkpoint`, {
        action, diff_sha256: review.diff_sha256,
      })
      onApprovals()
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }

  return <section className="card" aria-label="ตรวจข้อเสนอแก้ไข">
    <h3>ตรวจข้อเสนอแก้ไข</h3>
    {readError && <p role="alert">โหลดข้อเสนอไม่สำเร็จ</p>}
    {!readError && !review && <p role="status">กำลังโหลด diff…</p>}
    {review && <>
      <p>{review.files.join(', ')}</p>
      <pre aria-label={review.state === 'applied' ? 'Diff สำหรับย้อนการแก้ไข' : 'Diff ที่เสนอ'}>{review.diff}</pre>
      {review.verified && <p>ผลตรวจบนสำเนาผ่าน</p>}
      {review.state === 'applied' && <p>นำไปใช้แล้ว</p>}
      {review.state === 'rolled_back' && <p>ย้อนการแก้ไขแล้ว</p>}
      {['applying', 'rolling_back'].includes(review.state) && <p>กำลังเปลี่ยนไฟล์หรือรอตรวจสถานะการกู้คืน</p>}
      {review.state === 'previewed' && <>
        <p className="muted">ตรวจไวยากรณ์ Python และรูปแบบ JSON โดยไม่รันโค้ดในไฟล์</p>
        <button className="btn" disabled={busy} onClick={() => void request('verify_diff')}>ขออนุมัติให้ตรวจไฟล์</button>
        <button className="btn" disabled={busy || !review.verified} onClick={() => void request('apply_diff')}>ขออนุมัติให้ใช้ diff</button>
      </>}
      {review.state === 'applied' && <button className="btn" disabled={busy}
        onClick={() => void request('rollback_diff')}>ขออนุมัติให้ย้อนการแก้ไข</button>}
      {review.operations.map(operation => <div key={operation.id}>
        <button className="link" onClick={() => onOpen(operation.id)}>
          {actions[operation.action]} · {stateLabels[operation.state] ?? operation.state}
        </button>
      </div>)}
    </>}
    {error && <p role="alert">ส่งคำขอไม่ได้ กรุณาตรวจผลและสถานะล่าสุด</p>}
  </section>
}
