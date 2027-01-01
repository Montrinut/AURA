import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, type AuraApi } from '../api'
import { formatTime, stateLabels, stateStyle, terminalStates, uniqueTasks, workerName, type StateGroup, type TaskDetail, type TaskSummary } from '../components/task-data'
import { followTaskEvents, type Connection, type TaskEvent } from '../components/task-stream'
import { VerifiedWorkflowResult, workflowStepLabel } from '../components/task-result'
import { Icon } from '../components/icons'
import { Badge, Bar, Note, Skeleton } from '../components/ui'
import { CheckpointReview } from './CheckpointReview'

const connectionClass: Record<Connection, string> = {
  connecting: 'wait', live: 'live', reconnecting: 'wait', closed: 'end', failed: 'bad',
}
const groups: { id: StateGroup; title: string }[] = [
  { id: 'need', title: 'รอคุณตัดสินใจ' },
  { id: 'active', title: 'กำลังเดินอยู่' },
  { id: 'done', title: 'จบแล้ว' },
]

export function StateBadge({ state }: { state: string }) {
  const style = stateStyle(state)
  return <Badge tone={style.tone} icon={style.icon}>{stateLabels[state] ?? state}</Badge>
}

const streamLabels: Record<Connection, string> = {
  connecting: 'กำลังเชื่อมต่อเหตุการณ์', live: 'กำลังรับเหตุการณ์',
  reconnecting: 'กำลังเชื่อมต่อใหม่', closed: 'ได้รับเหตุการณ์ครบแล้ว',
  failed: 'รับเหตุการณ์ไม่ได้',
}

function TaskSubmissionForm({ api, onOpen }: { api: AuraApi; onOpen: (id: string) => void }) {
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)
  const submission = useRef<{ message: string; key: string } | null>(null)

  useEffect(() => () => request.current?.abort(), [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const message = draft.trim()
    if (!message || request.current) return

    const controller = new AbortController()
    request.current = controller
    if (submission.current?.message !== message) {
      submission.current = { message, key: crypto.randomUUID() }
    }
    setPending(true)
    setError('')
    try {
      const task = await api.mutate<{ task_id: string }>('POST', '/tasks', {
        message,
        worker: 'mock',
        require_approval: true,
        idempotency_key: submission.current.key,
      }, controller.signal)
      if (!controller.signal.aborted) {
        submission.current = null
        setDraft('')
        onOpen(task.task_id)
      }
    } catch {
      if (!controller.signal.aborted) setError('ส่งงานไม่สำเร็จ กรุณาลองอีกครั้ง')
    } finally {
      request.current = null
      if (!controller.signal.aborted) setPending(false)
    }
  }

  return <form className="new" aria-labelledby="task-submission-title"
    onSubmit={event => void submit(event)}>
    <h2 id="task-submission-title">สร้างงานจำลอง <Badge tone="mock">จำลอง</Badge></h2>
    <p className="dim" id="task-submission-help">งานจำลองจะเริ่มเมื่อคุณอนุมัติขอบเขตงาน</p>
    <label className="field-label">เป้าหมายงาน
      <textarea rows={2} value={draft} maxLength={8000} disabled={pending}
        aria-describedby="task-submission-help" onChange={event => setDraft(event.target.value)} />
    </label>
    {error && <Note tone="bad" role="alert">{error}</Note>}
    <div className="toolbar">
      <button className="btn fill" type="submit" disabled={pending || !draft.trim()}>
        {pending ? 'กำลังส่งงาน…' : 'ส่งงานเพื่อขออนุมัติ'}
      </button>
    </div>
  </form>
}

export function TasksPage({ api, onOpen, selectedId }: { api: AuraApi; onOpen: (id: string) => void; selectedId?: string | null }) {
  const [tasks, setTasks] = useState<TaskSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const rows = await api.get<TaskSummary[]>('/tasks?limit=100', controller.signal)
        if (controller.signal.aborted) return
        setTasks(uniqueTasks(rows))
        setError(false)
      } catch {
        if (!controller.signal.aborted) setError(true)
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false)
          timer = setTimeout(() => void load(), 5000)
        }
      }
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [api, attempt])

  return <section className="stack" aria-label="รายการงาน">
    <TaskSubmissionForm api={api} onOpen={onOpen} />
    {loading && <div role="status" className="stack"><span className="sr">กำลังโหลดงาน…</span><Skeleton lines={1} tag /><Skeleton lines={1} tag /></div>}
    {error && <Note tone="bad" role="alert" action={<button className="btn"
      onClick={() => setAttempt(n => n + 1)}>ลองใหม่</button>}>โหลดรายการงานไม่สำเร็จ</Note>}
    {!loading && !error && tasks.length === 0 && <div className="state"><Icon name="tasks" /><b>ยังไม่มีงาน</b></div>}
    {groups.map(group => {
      const rows = tasks.filter(task => stateStyle(task.state).group === group.id)
      return rows.length > 0 && <div className="group" key={group.id}>
        <h2>{group.title}<span>{rows.length}</span></h2>
        <ul>{rows.map(task => <li key={task.id}>
          <button className="row" aria-current={task.id === selectedId} onClick={() => onOpen(task.id)}>
            <span><b>{task.goal}</b><StateBadge state={task.state} /></span>
            <span className="dim">{workerName(task.requested_worker)} · {formatTime(task.created_at)}</span>
          </button>
        </li>)}</ul>
      </div>
    })}
  </section>
}

export function DetailPage({ api, taskId, onBack, onApprovals, onOpen }: {
  api: AuraApi; taskId: string; onBack: () => void; onApprovals: () => void; onOpen: (taskId: string) => void
}) {
  const taskPath = `/tasks/${encodeURIComponent(taskId)}` as const
  const [detail, setDetail] = useState<TaskDetail | null>(null)
  const [events, setEvents] = useState<TaskEvent[]>([])
  const [connection, setConnection] = useState<Connection>('connecting')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [reconnect, setReconnect] = useState(0)
  const cursor = useRef('')

  useEffect(() => {
    const controller = new AbortController()
    void api.get<TaskDetail>(taskPath, controller.signal).then(data => {
      if (!controller.signal.aborted) setDetail(data)
    }, () => { if (!controller.signal.aborted) setError('โหลดรายละเอียดงานไม่สำเร็จ') })
    return () => controller.abort()
  }, [api, taskPath, refresh])

  useEffect(() => {
    const controller = new AbortController()
    void followTaskEvents((cursor, signal) => api.taskEvents(taskId, cursor, signal), taskId, controller.signal,
      event => {
        cursor.current = event.id
        setEvents(previous => previous.some(item => item.id === event.id) ? previous : [...previous, event])
        if (event.type === 'task.updated' || event.type === 'workflow.step') {
          setRefresh(value => value + 1)
        }
      },
      state => {
        setConnection(state)
        if (state === 'closed') setRefresh(value => value + 1)
      }, undefined, cursor.current)
    return () => controller.abort()
  }, [api, taskId, reconnect])

  async function cancel() {
    setError('')
    setBusy(true)
    try { await api.mutate('POST', `${taskPath}/cancel`) }
    catch (error) {
      setError(error instanceof ApiError && error.status === 409 ? 'งานสิ้นสุดแล้ว' : 'ส่งคำขอยกเลิกไม่สำเร็จ')
    } finally {
      setBusy(false)
      setRefresh(value => value + 1)
    }
  }

  const progress = [...events].reverse().find(event => event.type === 'task.progress' &&
    typeof event.data.percent === 'number' && event.data.percent >= 0 && event.data.percent <= 100)
  const summary = detail?.result?.summary
  const resultDetails = detail?.result?.details
  const hasCheckpoint = typeof resultDetails === 'object' && resultDetails !== null && 'checkpoint_id' in resultDetails
  return <div className="stack in">
    <div className="toolbar">
      <button className="back" onClick={onBack}><Icon name="back" />กลับไปรายการงาน</button>
      <span className={`conn ${connectionClass[connection]}`} role="status">{streamLabels[connection]}</span>
      {connection === 'failed' && <button className="btn" onClick={() => setReconnect(n => n + 1)}>เชื่อมต่อใหม่</button>}
    </div>
    {error && <Note tone="bad" role="alert" action={<button className="btn" onClick={() => {
      setError(''); setRefresh(n => n + 1)
    }}>โหลดใหม่</button>}>{error}</Note>}
    {detail && <section className="det" aria-label="รายละเอียดงาน">
      <div className="tags">
        <StateBadge state={detail.state} />
        {detail.requested_worker === 'mock' && <Badge tone="mock">จำลอง</Badge>}
      </div>
      <h2 className="goal">{detail.goal}</h2>
      <dl className="facts">
        <div><dt>ตัวประมวลผล</dt><dd>{workerName(detail.requested_worker)}</dd></div>
        <div><dt>สร้างเมื่อ</dt><dd>{formatTime(detail.created_at)}</dd></div>
        {detail.deadline && <div><dt>กำหนดเวลา</dt><dd>{formatTime(detail.deadline)}</dd></div>}
      </dl>
      {progress && <div className="task-progress">
        <div className="lab"><span>ความคืบหน้า {String(progress.data.percent)}% {progress.data.mock === true && '(จำลอง)'}</span></div>
        <Bar value={Number(progress.data.percent)} label="ความคืบหน้า" />
      </div>}
      {detail.steps && detail.steps.length > 1 && <section className="card" aria-label="แผนเวิร์กโฟลว์">
        <h3>แผนเวิร์กโฟลว์</h3>
        <ol>{detail.steps.map(step => {
          const ended = terminalStates.has(detail.state)
          const verified = step.evidence.verified
          const state = ended && !step.started ? 'ไม่ได้เริ่ม'
            : ended && verified === undefined && step.state !== 'SUCCEEDED' ? 'หยุดก่อนยืนยันผล'
            : stateLabels[step.state] ?? step.state
          return <li key={step.ordinal}>
            <strong>{step.ordinal + 1}. {workflowStepLabel(step.tool) ?? 'ขั้นตอน'} · {state}</strong>
            {step.depends_on.length > 0 && <p>รอขั้น {step.depends_on.map(index => index + 1).join(', ')}</p>}
            {verified === true && <p>ยืนยันผลแล้ว</p>}
            {verified === false && <p>ตรวจผลไม่ผ่าน</p>}
            {typeof step.evidence.entries === 'number' && <p>{step.evidence.entries} รายการ</p>}
            {typeof step.evidence.controls === 'number' && verified === true && <p>{step.evidence.controls} ปุ่มหรือเมนู</p>}
          </li>
        })}</ol>
      </section>}
      {detail.result && <section className="card">
        <h3>ผลลัพธ์ {detail.result.mock === true && '(จำลอง)'}</h3>
        {typeof summary === 'string' && <p>{summary}</p>}
        {detail.requested_worker === 'verified_workflow' && <VerifiedWorkflowResult result={detail.result} />}
        {detail.result.error_code === 'checkpoint_conflict' && <p role="alert">ไฟล์จริงเปลี่ยนจากที่อนุมัติ ระบบหยุดการเขียน</p>}
        <details><summary>ข้อมูลผลลัพธ์</summary><pre>{JSON.stringify(detail.result, null, 2)}</pre></details>
      </section>}
      {hasCheckpoint && <CheckpointReview api={api} originId={taskId} onApprovals={onApprovals} onOpen={onOpen} />}
      {!terminalStates.has(detail.state) && detail.state !== 'CANCEL_REQUESTED' &&
        <div className="toolbar"><button className="btn bad" disabled={busy} onClick={() => void cancel()}>
          {busy ? 'กำลังส่งคำขอ…' : 'ขอยกเลิกงาน'}
        </button></div>}
    </section>}
    {!detail && !error && <div role="status" className="stack"><span className="sr">กำลังโหลดรายละเอียด…</span><Skeleton lines={3} tag /></div>}
    <section className="card">
      <h2>เหตุการณ์ของงาน</h2>
      {!events.length && <p className="muted">ยังไม่ได้รับเหตุการณ์</p>}
      <ol className="tl" style={{ marginTop: 14 }}>{events.map(event => <li key={event.id}>
        <div>{event.type === 'task.progress'
          ? `ความคืบหน้า ${String(event.data.percent ?? '—')}% ${event.data.mock === true ? '(จำลอง)' : ''}`
          : event.type === 'workflow.step'
            ? `${workflowStepLabel(event.data.operation) ?? 'ตรวจขั้นตอน'} · ${stateLabels[String(event.data.step_state)] ?? 'รอตรวจ'}`
            : stateLabels[String(event.data.state)] ?? event.type}
          {typeof event.data.reason === 'string' && <small>{event.data.reason}</small>}
        </div>
        <small className="mono">#{event.id}</small>
      </li>)}</ol>
    </section>
  </div>
}
