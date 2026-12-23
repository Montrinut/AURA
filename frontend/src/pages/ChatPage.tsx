import { useEffect, useRef, useState, type FormEvent } from 'react'
import { ApiError, type AuraApi } from '../api'
import { formatTime } from '../components/task-data'

interface Conversation { id: string; title: string }
interface Message { id: string; role: string; content: string; created_at: string }
interface Turn { task_id: string | null }
type Worker = 'auto' | 'local'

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
  const [taskId, setTaskId] = useState<string | null>(null)
  const inFlight = useRef(false)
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
    setTaskId(null)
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
    setTaskId(null)
    if (unsent.current?.conversation !== selected || unsent.current.text !== text || unsent.current.worker !== worker) {
      unsent.current = { conversation: selected, text, worker, key: crypto.randomUUID() }
    }
    try {
      const turn = await api.mutate<Turn>('POST', `/conversations/${encodeURIComponent(selected)}/messages`, {
        message: text, worker, idempotency_key: unsent.current.key,
      })
      unsent.current = null
      setDraft('')
      setTaskId(turn.task_id)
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

  return <div className="screen-stack">
    <div className="screen-toolbar">
      <label className="field-label">บทสนทนา
        <select value={selected} disabled={pending || !conversations.length}
          onChange={event => select(event.target.value)}>
          <option value="" disabled>เลือกบทสนทนา</option>
          {conversations.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <button className="secondary-button" disabled={pending || loading} onClick={() => void create()}>สร้างบทสนทนา</button>
    </div>
    <section className="panel workspace-panel message-panel" aria-label="ข้อความ">
      {(loading || historyLoading) && <p className="muted" role="status">กำลังโหลดบทสนทนา…</p>}
      {loadError && <div role="alert" className="feedback">
        {loadError}
        <button className="secondary-button" onClick={() => {
          setLoadError('')
          if (selected) setRefresh(n => n + 1)
          else { setLoading(true); setRetry(n => n + 1) }
        }}>ลองใหม่</button>
      </div>}
      {!loading && !historyLoading && !messages.length && !loadError &&
        <p className="muted">{selected ? 'พิมพ์ข้อความเพื่อเริ่มคุย' : 'สร้างบทสนทนาเพื่อเริ่มคุย'}</p>}
      <ol className="message-list">
        {messages.map(message => <li key={message.id} data-role={message.role}>
          <div className="message-meta"><strong>{message.role === 'user' ? 'คุณ' : 'AURA'}</strong>
            <time dateTime={message.created_at}>{formatTime(message.created_at)}</time></div>
          <p>{message.content}</p>
        </li>)}
      </ol>
      {taskId && <button className="secondary-button" onClick={() => onOpenTask(taskId)}>ดูงานที่สร้าง</button>}
    </section>
    <form className="panel workspace-panel composer" onSubmit={event => void send(event)}>
      <label className="field-label">ข้อความ
        <textarea rows={3} value={draft} disabled={!selected || pending} maxLength={8000}
          onChange={event => setDraft(event.target.value)} />
      </label>
      {notice && <p className="feedback" role="alert">{notice}</p>}
      <div className="screen-toolbar">
        <label className="field-label">ตัวประมวลผล
          <select value={worker} disabled={pending} onChange={event => setWorker(event.target.value as Worker)}>
            <option value="auto">อัตโนมัติ</option>
            <option value="local">ในเครื่อง</option>
            <option disabled>Codex (ยังไม่เปิดใช้)</option>
            <option disabled>Claude Code (ยังไม่เปิดใช้)</option>
          </select>
        </label>
        <button className="primary-button" disabled={!selected || pending || !draft.trim()}>
          {pending ? 'กำลังส่ง…' : 'ส่งข้อความ'}
        </button>
      </div>
    </form>
  </div>
}
