import { useEffect, useRef, useState } from 'react'
import { ApiError, type AuraApi } from '../api'
import type { Approval } from '../components/task-data'
import { ApprovalCard, decisionBody, type Decision } from './ApprovalsPage'
import { ChatPage } from './ChatPage'
import { ResourcesPage } from './ResourcesPage'
import { DetailPage, TasksPage } from './TasksPage'
import { Icon } from '../components/icons'
import { Note, Skeleton, useMediaQuery } from '../components/ui'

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
  const wide = useMediaQuery('(min-width: 900px)')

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
  }, [api, refresh, tasksView])

  async function decide(approval: Approval, decision: Decision) {
    if (locked.current) return
    locked.current = true
    setPending(approval.id)
    setActionError('')
    try {
      await api.mutate('POST', `/approvals/${encodeURIComponent(approval.id)}/decision`, decisionBody(approval, decision))
      setApprovals(current => current.filter(item => item.id !== approval.id))
      // Bring the next request's heading under the thumb instead of its buttons.
      requestAnimationFrame(() => document.querySelector('.aps')?.scrollIntoView?.({ block: 'start' }))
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

  const banner = !readFailed && approvals.length > 0 && tasksView !== 'approvals' &&
    <div className="need" role="status">
      <span>มี {approvals.length} คำขอรออนุมัติ</span>
      <button className="btn" onClick={() => onTasksView('approvals')}>ตรวจคำขอ</button>
    </div>
  return <div className="stack">
    {banner}
    {section === 'chat' && <ChatPage api={api} onOpenTask={onOpenTask} />}
    {section === 'resources' && <ResourcesPage api={api} />}
    {section === 'tasks' && tasksView === 'list' && <div className="stack in">
      <div className="toolbar"><button className="btn" onClick={() => onTasksView('approvals')}>
        <Icon name="shield" />ดูคำขออนุมัติ</button></div>
      <TasksPage api={api} onOpen={onOpenTask} />
    </div>}
    {section === 'tasks' && tasksView === 'detail' && taskId && (wide
      ? <div className="split two">
        <TasksPage api={api} onOpen={onOpenTask} selectedId={taskId} />
        <DetailPage key={taskId} api={api} taskId={taskId} onBack={() => onTasksView('list')}
          onApprovals={() => onTasksView('approvals')} onOpen={onOpenTask} />
      </div>
      : <DetailPage key={taskId} api={api} taskId={taskId} onBack={() => onTasksView('list')}
        onApprovals={() => onTasksView('approvals')} onOpen={onOpenTask} />)}
    {section === 'tasks' && tasksView === 'approvals' && <section className="stack in" aria-label="คำขออนุมัติ">
      <div className="toolbar">
        <h2 className="grow">การอนุมัติ</h2>
        <button className="back" onClick={() => onTasksView('list')}><Icon name="back" />กลับไปรายการงาน</button>
      </div>
      {actionError && <Note tone="warn" role="alert">{actionError}</Note>}
      {readFailed && <Note tone="bad" role="alert" action={<button className="btn"
        onClick={() => setRefresh(n => n + 1)}>ลองใหม่</button>}>โหลดคำขอไม่สำเร็จ</Note>}
      {!ready && <div role="status"><span className="sr">กำลังโหลดคำขอ…</span><Skeleton lines={4} tag /></div>}
      {ready && !readFailed && !approvals.length &&
        <div className="state"><Icon name="shield" /><b>ไม่มีคำขอรออนุมัติ</b></div>}
      <div className="aps">
        {!readFailed && approvals.map(approval => <ApprovalCard key={approval.id} approval={approval}
          api={api} pending={pending !== null} onDecision={decide} onOpen={onOpenTask} />)}
      </div>
    </section>}
  </div>
}
