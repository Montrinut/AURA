export const stateLabels: Record<string, string> = {
  QUEUED: 'อยู่ในคิว', PLANNING: 'กำลังวางแผน', WAITING_APPROVAL: 'รออนุมัติ',
  READY: 'พร้อมเริ่ม', RUNNING: 'กำลังทำงาน', VERIFYING: 'กำลังตรวจสอบ',
  SUCCEEDED: 'เสร็จแล้ว', FAILED: 'ล้มเหลว', TIMED_OUT: 'หมดเวลา',
  DENIED: 'ถูกปฏิเสธ', EXPIRED: 'หมดอายุ', CANCEL_REQUESTED: 'กำลังยกเลิก',
  CANCELLED: 'ยกเลิกแล้ว', INTERRUPTED: 'ถูกขัดจังหวะ',
}

export const terminalStates = new Set([
  'SUCCEEDED', 'FAILED', 'TIMED_OUT', 'DENIED', 'EXPIRED', 'CANCELLED', 'INTERRUPTED',
])

export interface TaskSummary {
  id: string
  goal: string
  state: string
  requested_worker: string
  conversation_id: string | null
  project_id: string | null
  created_at: string
  deadline: string | null
}

export interface TaskDetail extends TaskSummary {
  result: Record<string, unknown> | null
}

export interface Approval {
  id: string
  task_id: string
  scope_hash: string
  scope_json: Record<string, unknown>
  expires_at: string
}

export function formatTime(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString('th-TH', {
    dateStyle: 'medium', timeStyle: 'short',
  })
}

export function workerName(worker: string): string {
  return ({ mock: 'Mock (จำลอง)', local_tools: 'เครื่องมือในเครื่อง', local: 'ในเครื่อง', auto: 'อัตโนมัติ' } as Record<string, string>)[worker] ?? worker
}

export function uniqueTasks(tasks: TaskSummary[]): TaskSummary[] {
  return [...new Map(tasks.map(task => [task.id, task])).values()]
}
