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

export type StateTone = 'need' | 'run' | 'ok' | 'bad' | 'off'
export type StateGroup = 'need' | 'active' | 'done'
export type StateIcon = 'clock' | 'spinner' | 'check' | 'alert' | 'ban'

const stateMeta: Record<string, { tone: StateTone; icon: StateIcon; group: StateGroup }> = {
  WAITING_APPROVAL: { tone: 'need', icon: 'clock', group: 'need' },
  QUEUED: { tone: 'run', icon: 'clock', group: 'active' },
  PLANNING: { tone: 'run', icon: 'spinner', group: 'active' },
  READY: { tone: 'run', icon: 'clock', group: 'active' },
  RUNNING: { tone: 'run', icon: 'spinner', group: 'active' },
  VERIFYING: { tone: 'run', icon: 'spinner', group: 'active' },
  CANCEL_REQUESTED: { tone: 'run', icon: 'spinner', group: 'active' },
  SUCCEEDED: { tone: 'ok', icon: 'check', group: 'done' },
  FAILED: { tone: 'bad', icon: 'alert', group: 'done' },
  TIMED_OUT: { tone: 'bad', icon: 'alert', group: 'done' },
  DENIED: { tone: 'bad', icon: 'ban', group: 'done' },
  EXPIRED: { tone: 'bad', icon: 'clock', group: 'done' },
  INTERRUPTED: { tone: 'bad', icon: 'alert', group: 'done' },
  CANCELLED: { tone: 'off', icon: 'ban', group: 'done' },
}

/** Unknown states are shown neutrally and never grouped as finished. */
export function stateStyle(state: string) {
  return stateMeta[state] ?? { tone: 'off' as StateTone, icon: 'alert' as StateIcon, group: 'active' as StateGroup }
}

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
  steps?: WorkflowStep[]
}

export interface WorkflowStep {
  ordinal: number
  tool: string | null
  state: string
  depends_on: number[]
  started: boolean
  evidence: Record<string, unknown>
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
