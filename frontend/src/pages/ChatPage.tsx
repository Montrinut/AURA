import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, type AuraApi } from '../api'
import { formatTime, stateLabels, stateStyle, terminalStates, type TaskDetail } from '../components/task-data'
import { ToolOutputView, parseToolOutputs } from '../components/task-result'
import { Icon } from '../components/icons'
import { Badge, Loading, Note, Skeleton, useMediaQuery } from '../components/ui'

interface Conversation { id: string; title: string }
interface Message { id: string; role: string; content: string; created_at: string; task_id?: string | null }
interface Turn { task_id: string | null }
type Worker = 'auto' | 'local'

const POLL_MS = 1500
const POLL_LIMIT = 40
const APPROVAL_POLL_LIMIT = Math.ceil(11 * 60 * 1000 / POLL_MS)

/** Shows a queued task's outcome inside the chat; it follows the task until it ends. */
function TaskCard({ api, taskId, onOpenTask }: { api: AuraApi; taskId: string; onOpenTask: (id: string) => void }) {
  const [task, setTask] = useState<TaskDetail | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    let attempts = 0
    const load = () => {
      attempts += 1
      void api.get<TaskDetail>(`/tasks/${encodeURIComponent(taskId)}`, controller.signal).then(data => {
        if (controller.signal.aborted) return
        setTask(data)
        setFailed(false)
        const limit = data.requested_worker === 'project_terminal' ? APPROVAL_POLL_LIMIT : POLL_LIMIT
        if (!terminalStates.has(data.state) && attempts < limit) timer = setTimeout(load, POLL_MS)
      }, () => { if (!controller.signal.aborted) setFailed(true) })
    }
    load()
    return () => { controller.abort(); if (timer) clearTimeout(timer) }
  }, [api, taskId])

  const outputs = task && (task.state === 'SUCCEEDED' || task.requested_worker === 'project_terminal')
    ? parseToolOutputs(task.result) : []
  const style = task ? stateStyle(task.state) : null
  return <div className="res" aria-live="polite">
    {!task && !failed && <Loading>กำลังโหลดผลลัพธ์…</Loading>}
    {failed && !task && <p className="muted">โหลดสถานะงานไม่สำเร็จ ดูได้ที่หน้างาน</p>}
    {task && style && !terminalStates.has(task.state) && <Loading>{stateLabels[task.state] ?? task.state}…</Loading>}
    {task && style && terminalStates.has(task.state) && task.state !== 'SUCCEEDED' &&
      <Badge tone={style.tone} icon={style.icon}>{stateLabels[task.state] ?? task.state}</Badge>}
    {task?.result?.error_code === 'terminal_scope_unavailable' &&
      <p>ขอบเขตงานเดิมใช้ไม่ได้แล้ว ตรวจไฟล์และส่งคำขอใหม่เพื่ออนุมัติอีกครั้ง</p>}
    {outputs.map((output, index) => <ToolOutputView key={index} output={output} />)}
    <button className="btn" onClick={() => onOpenTask(taskId)}>ดูรายละเอียดงาน</button>
  </div>
}

export function ChatPage({ api, onOpenTask }: { api: AuraApi; onOpenTask: (id: string) => void }) {
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [selected, setSelected] = useState('')
  const [messages, setMessages] = useState<Message[]>([])
  const [draft, setDraft] = useState('')
  const [worker, setWorker] = useState<Worker>('auto')
  const [notice, setNotice] = useState('')
  const [loadError, setLoadError] = useState('')
  const [pending, setPending] = useState(false)
  const [loading, setLoading] = useState(true)
  const [historyLoading, setHistoryLoading] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const [retry, setRetry] = useState(0)
  const inFlight = useRef(false)
  const wide = useMediaQuery('(min-width: 1100px)')
  const bottom = useRef<HTMLDivElement>(null)
  const unsent = useRef<{ conversation: string; text: string; worker: Worker; key: string } | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    void api.get<Conversation[]>('/conversations?limit=50', controller.signal).then(rows => {
      if (controller.signal.aborted) return
      setConversations(rows)
      setSelected(current => current || rows[0]?.id || '')
    }, () => {
      if (!controller.signal.aborted) setLoadError('โหลดรายการบทสนทนาไม่สำเร็จ')
    }).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [api, retry])

  useEffect(() => {
    if (!selected) return
    const controller = new AbortController()
    setHistoryLoading(true)
    void api.get<Message[]>(`/conversations/${encodeURIComponent(selected)}/messages?limit=100`, controller.signal).then(rows => {
      if (!controller.signal.aborted) setMessages(rows)
    }, () => {
      if (!controller.signal.aborted) setLoadError('โหลดข้อความไม่สำเร็จ')
    }).finally(() => { if (!controller.signal.aborted) setHistoryLoading(false) })
    return () => controller.abort()
  }, [api, selected, refresh])

  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'end', behavior: 'auto' })
  }, [messages.length, pending])

  async function create() {
    if (inFlight.current) return
    inFlight.current = true
    setPending(true)
    setNotice('')
    try {
      const row = await api.mutate<Conversation>('POST', '/conversations', { title: 'บทสนทนาใหม่' })
      setConversations(current => [row, ...current.filter(item => item.id !== row.id)])
      select(row.id)
    } catch {
      setNotice('สร้างบทสนทนาไม่สำเร็จ กรุณาลองอีกครั้ง')
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }

  function select(id: string) {
    setSelected(id)
    setMessages([])
    setNotice('')
    setLoadError('')
    setHistoryLoading(true)
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const text = draft.trim()
    if (!selected || !text || inFlight.current) return
    inFlight.current = true
    setPending(true)
    setNotice('')
    if (unsent.current?.conversation !== selected || unsent.current.text !== text || unsent.current.worker !== worker) {
      unsent.current = { conversation: selected, text, worker, key: crypto.randomUUID() }
    }
    try {
      await api.mutate<Turn>('POST', `/conversations/${encodeURIComponent(selected)}/messages`, {
        message: text, worker, idempotency_key: unsent.current.key,
      })
      unsent.current = null
      setDraft('')
      setLoadError('')
      setRefresh(current => current + 1)
    } catch (error) {
      setNotice(error instanceof ApiError && error.status === 503
        ? 'บริการโมเดลในเครื่องยังไม่พร้อม กรุณาลองอีกครั้ง'
        : 'ส่งข้อความไม่สำเร็จ กรุณาลองอีกครั้ง')
    } finally {
      inFlight.current = false
      setPending(false)
    }
  }

  const picker = wide
    ? <aside className="convs card" aria-label="รายการบทสนทนา">
      <button className="btn fill" disabled={pending || loading} onClick={() => void create()}>
        <Icon name="plus" />สร้างบทสนทนา
      </button>
      {conversations.map(item => <button key={item.id} type="button" aria-current={item.id === selected}
        disabled={pending} onClick={() => select(item.id)}>{item.title}</button>)}
    </aside>
    : <div className="toolbar">
      <label className="field-label grow">บทสนทนา
        <select value={selected} disabled={pending || !conversations.length}
          onChange={event => select(event.target.value)}>
          <option value="" disabled>เลือกบทสนทนา</option>
          {conversations.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <button className="btn" disabled={pending || loading} onClick={() => void create()}>
        <Icon name="plus" />สร้างบทสนทนา
      </button>
    </div>
  return <div className="chat in">
    {picker}
    <div className="stack">
      <section className="log" aria-label="ข้อความ">
        {(loading || historyLoading) && <div role="status" className="stack">
          <span className="sr">กำลังโหลดบทสนทนา…</span>
          <Skeleton lines={2} /><Skeleton lines={1} />
        </div>}
        {loadError && <Note tone="bad" role="alert" action={<button className="btn" onClick={() => {
          setLoadError('')
          if (selected) setRefresh(n => n + 1)
          else { setLoading(true); setRetry(n => n + 1) }
        }}>ลองใหม่</button>}>{loadError}</Note>}
        {!loading && !historyLoading && !messages.length && !loadError &&
          <div className="state"><Icon name="chat" /><b>{selected ? 'พิมพ์ข้อความเพื่อเริ่มคุย' : 'สร้างบทสนทนาเพื่อเริ่มคุย'}</b></div>}
        <ol>
          {messages.map((message, index) => <li key={message.id} className={`msg${message.role === 'user' ? ' me' : ''}`}
            data-role={message.role}>
            <header><strong>{message.role === 'user' ? 'คุณ' : 'AURA'}</strong>
              <time dateTime={message.created_at}>{formatTime(message.created_at)}</time></header>
            <p>{message.content}</p>
            {message.role !== 'user' && messages[index - 1]?.task_id &&
              <TaskCard api={api} taskId={messages[index - 1]!.task_id!} onOpenTask={onOpenTask} />}
          </li>)}
          {pending && <li className="msg" aria-hidden="true"><span className="dots"><i /><i /><i /></span></li>}
        </ol>
        <div ref={bottom} className="end" />
      </section>
      <form className="comp" onSubmit={event => void send(event)}>
        {notice && <Note tone="bad" role="alert">{notice}</Note>}
        <label className="field-label">
          <span className="sr">ข้อความ</span>
          <textarea rows={2} value={draft} disabled={!selected || pending} maxLength={8000}
            placeholder="พิมพ์ข้อความถึง AURA" onChange={event => setDraft(event.target.value)} />
        </label>
        <div className="seg">
          <label htmlFor="chat-worker">ตัวประมวลผล</label>
          <select id="chat-worker" value={worker} disabled={pending} onChange={event => setWorker(event.target.value as Worker)}>
            <option value="auto">อัตโนมัติ</option>
            <option value="local">ในเครื่อง</option>
            <option disabled>Codex (ยังไม่เปิดใช้)</option>
            <option disabled>Claude Code (ยังไม่เปิดใช้)</option>
          </select>
          <span className={`count${draft.length > 7600 ? ' hot' : ''}`}>{draft.length}/8000</span>
          <button className="btn fill" disabled={!selected || pending || !draft.trim()}>
            <Icon name="send" />{pending ? 'กำลังส่ง…' : 'ส่งข้อความ'}
          </button>
        </div>
      </form>
    </div>
  </div>
}
