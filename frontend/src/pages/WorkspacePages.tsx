import { useEffect, useRef, useState } from 'react'
import { ApiError, type AuraApi } from '../api'
import type { Approval } from '../components/task-data'
import { ApprovalCard, decisionBody, type Decision } from './ApprovalsPage'
import { ChatPage } from './ChatPage'
import { DetailPage, TasksPage } from './TasksPage'

export type TasksView = 'list' | 'detail' | 'approvals'

export function WorkspacePages({ api, section, tasksView, taskId, onOpenTask, onTasksView }: {
  api: AuraApi
  section: 'chat' | 'tasks' | 'resources'
  tasksView: TasksView
  taskId: string | null
  onOpenTask: (id: string) => void
  onTasksView: (view: TasksView) => void
}) {
  const [approvals, setApprovals] = useState<Approval[]>([])
  const [readFailed, setReadFailed] = useState(false)
  const [ready, setReady] = useState(false)
  const [actionError, setActionError] = useState('')
  const [pending, setPending] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  const locked = useRef(false)

  useEffect(() => {
    const controller = new AbortController()
    let timer: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const rows = await api.get<Approval[]>('/approvals', controller.signal)
        if (controller.signal.aborted) return
        setApprovals(rows)
        setReadFailed(false)
      } catch {
        if (!controller.signal.aborted) setReadFailed(true)
      } finally {
        if (!controller.signal.aborted) {
          setReady(true)
          timer = setTimeout(() => void load(), 5000)
        }
      }
    }
    void load()
    return () => { controller.abort(); clearTimeout(timer) }
  }, [api, refresh])

  async function decide(approval: Approval, decision: Decision) {
    if (locked.current) return
    locked.current = true
    setPending(approval.id)
    setActionError('')
    try {
      await api.mutate('POST', `/approvals/${encodeURIComponent(approval.id)}/decision`, decisionBody(approval, decision))
      setApprovals(current => current.filter(item => item.id !== approval.id))
    } catch (error) {
      if (error instanceof ApiError && [404, 409].includes(error.status)) {
        setApprovals(current => current.filter(item => item.id !== approval.id))
        setActionError('คำขอหมดอายุหรือขอบเขตเปลี่ยนแล้ว กรุณาตรวจข้อมูลล่าสุดก่อนตัดสินใจ')
      } else {
        setActionError('ส่งผลการตัดสินใจไม่สำเร็จ กรุณาลองอีกครั้ง')
      }
    } finally {
      locked.current = false
      setPending(null)
      setRefresh(n => n + 1)
    }
  }

  return <div className="screen-stack">
    {!readFailed && approvals.length > 0 && tasksView !== 'approvals' && <div className="approval-banner">
      <span>มี {approvals.length} คำขอรออนุมัติ</span>
      <button className="secondary-button" onClick={() => onTasksView('approvals')}>ตรวจคำขอ</button>
    </div>}
    {section === 'chat' && <ChatPage api={api} onOpenTask={onOpenTask} />}
    {section === 'resources' && <div className="panel workspace-panel"><p className="muted">ยังไม่เปิดใช้งานส่วนนี้</p></div>}
    {section === 'tasks' && tasksView === 'list' && <>
      <div className="screen-toolbar"><button className="secondary-button" onClick={() => onTasksView('approvals')}>ดูคำขออนุมัติ</button></div>
      <TasksPage api={api} onOpen={onOpenTask} />
    </>}
    {section === 'tasks' && tasksView === 'detail' && taskId &&
      <DetailPage key={taskId} api={api} taskId={taskId} onBack={() => onTasksView('list')} />}
    {section === 'tasks' && tasksView === 'approvals' && <section className="screen-stack" aria-label="คำขออนุมัติ">
      <div className="screen-toolbar">
        <h2>การอนุมัติ</h2>
        <button className="secondary-button" onClick={() => onTasksView('list')}>กลับไปรายการงาน</button>
      </div>
      {actionError && <p className="feedback" role="alert">{actionError}</p>}
      {readFailed && <div className="feedback" role="alert">โหลดคำขอไม่สำเร็จ <button className="secondary-button"
        onClick={() => setRefresh(n => n + 1)}>ลองใหม่</button></div>}
      {!ready && <p className="muted" role="status">กำลังโหลดคำขอ…</p>}
      {ready && !readFailed && !approvals.length && <p className="muted">ไม่มีคำขอรออนุมัติ</p>}
      {!readFailed && approvals.map(approval => <ApprovalCard key={approval.id} approval={approval}
        pending={pending !== null} onDecision={decide} onOpen={onOpenTask} />)}
    </section>}
  </div>
}
