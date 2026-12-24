import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, type AuraApi } from '../api'
import { formatTime, stateLabels, terminalStates, uniqueTasks, workerName, type TaskDetail, type TaskSummary } from '../components/task-data'
import { followTaskEvents, type Connection, type TaskEvent } from '../components/task-stream'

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

  return <form className="panel workspace-panel composer" aria-labelledby="task-submission-title"
    onSubmit={event => void submit(event)}>
    <h2 id="task-submission-title">สร้างงานจำลอง</h2>
    <p className="muted" id="task-submission-help">งานจำลองจะเริ่มเมื่อคุณอนุมัติขอบเขตงาน</p>
    <label className="field-label">เป้าหมายงาน
      <textarea rows={2} value={draft} maxLength={8000} disabled={pending}
        aria-describedby="task-submission-help" onChange={event => setDraft(event.target.value)} />
    </label>
    {error && <p className="feedback" role="alert">{error}</p>}
    <div className="screen-toolbar">
      <button className="primary-button" type="submit" disabled={pending || !draft.trim()}>
        {pending ? 'กำลังส่งงาน…' : 'ส่งงานเพื่อขออนุมัติ'}
      </button>
    </div>
  </form>
}

export function TasksPage({ api, onOpen }: { api: AuraApi; onOpen: (id: string) => void }) {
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

  return <section className="screen-stack" aria-label="รายการงาน">
    <TaskSubmissionForm api={api} onOpen={onOpen} />
    {loading && <p className="muted" role="status">กำลังโหลดงาน…</p>}
    {error && <div role="alert" className="feedback">โหลดรายการงานไม่สำเร็จ <button className="secondary-button"
      onClick={() => setAttempt(n => n + 1)}>ลองใหม่</button></div>}
    {!loading && !error && tasks.length === 0 && <div className="panel workspace-panel"><p className="muted">ยังไม่มีงาน</p></div>}
    <ul className="task-list">
      {tasks.map(task => <li key={task.id}>
        <button className="panel task-row" onClick={() => onOpen(task.id)}>
          <span><strong>{task.goal}</strong><span className="muted row-meta">
            {workerName(task.requested_worker)} · {formatTime(task.created_at)}
          </span></span>
          <span className="state-badge">{stateLabels[task.state] ?? task.state}</span>
        </button>
      </li>)}
    </ul>
  </section>
}

export function DetailPage({ api, taskId, onBack }: { api: AuraApi; taskId: string; onBack: () => void }) {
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
        if (event.type === 'task.updated') setRefresh(value => value + 1)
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
  return <div className="screen-stack">
    <div className="screen-toolbar">
      <button className="secondary-button" onClick={onBack}>กลับไปรายการงาน</button>
      <span className="muted" role="status">{streamLabels[connection]}</span>
      {connection === 'failed' && <button className="secondary-button" onClick={() => setReconnect(n => n + 1)}>เชื่อมต่อใหม่</button>}
    </div>
    {error && <p role="alert" className="feedback">{error} <button className="secondary-button" onClick={() => {
      setError(''); setRefresh(n => n + 1)
    }}>โหลดใหม่</button></p>}
    {detail && <section className="panel workspace-panel" aria-label="รายละเอียดงาน">
      <span className="state-badge">{stateLabels[detail.state] ?? detail.state}</span>
      <h2 className="task-goal">{detail.goal}</h2>
      <p className="muted">{workerName(detail.requested_worker)} · {formatTime(detail.created_at)}</p>
      {detail.deadline && <p className="muted">กำหนดเวลา {formatTime(detail.deadline)}</p>}
      {progress && <div className="task-progress">
        <label>ความคืบหน้า {String(progress.data.percent)}% {progress.data.mock === true && '(จำลอง)'}
          <progress max={100} value={Number(progress.data.percent)} /></label>
      </div>}
      {detail.result && <section className="result-panel">
        <h3>ผลลัพธ์ {detail.result.mock === true && '(จำลอง)'}</h3>
        {typeof summary === 'string' && <p>{summary}</p>}
        <details><summary>ข้อมูลผลลัพธ์</summary><pre>{JSON.stringify(detail.result, null, 2)}</pre></details>
      </section>}
      {!terminalStates.has(detail.state) && detail.state !== 'CANCEL_REQUESTED' &&
        <button className="secondary-button" disabled={busy} onClick={() => void cancel()}>
          {busy ? 'กำลังส่งคำขอ…' : 'ขอยกเลิกงาน'}
        </button>}
    </section>}
    {!detail && !error && <p role="status" className="muted">กำลังโหลดรายละเอียด…</p>}
    <section className="panel workspace-panel">
      <h2>เหตุการณ์ของงาน</h2>
      {!events.length && <p className="muted">ยังไม่ได้รับเหตุการณ์</p>}
      <ol className="event-list">{events.map(event => <li key={event.id}>
        <span className="muted">#{event.id}</span>
        <div>{event.type === 'task.progress'
          ? `ความคืบหน้า ${String(event.data.percent ?? '—')}% ${event.data.mock === true ? '(จำลอง)' : ''}`
          : stateLabels[String(event.data.state)] ?? event.type}
          {typeof event.data.reason === 'string' && <p className="muted">{event.data.reason}</p>}
        </div>
      </li>)}</ol>
    </section>
  </div>
}
