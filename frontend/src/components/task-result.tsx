import { Bar } from './ui'

interface Gpu { index: number; utilization: number | null; memoryUsedMib: number | null; memoryTotalMib: number | null }
export type ToolOutput =
  | { kind: 'status'; cpu: number | null; ramUsed: number | null; ramTotal: number | null; gpus: Gpu[] | null; battery: number | null; plugged: boolean | null }
  | { kind: 'files'; entries: { name: string; directory: boolean }[]; truncated: boolean }
  | { kind: 'downloads'; status: string; controls: { role: string; name: string }[]; truncated: boolean }
  | { kind: 'terminal'; stdout: string; exitCode: number | null; truncated: boolean }
  | { kind: 'explorer'; status: string }
  | { kind: 'unknown'; tool: string }

const record = (value: unknown): Record<string, unknown> | null =>
  typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null
const num = (value: unknown): number | null => typeof value === 'number' && Number.isFinite(value) ? value : null

const cloudErrors: Record<string, string> = {
  auth_required: 'ต้องลงชื่อเข้าใช้ CLI บนเครื่องโฮสต์',
  rate_limited: 'ผู้ให้บริการจำกัดอัตราการใช้งาน',
  unavailable: 'ไม่พบ CLI ที่กำหนดบนเครื่องโฮสต์',
  workspace_denied: 'ขอบเขตที่อนุมัติใช้ไม่ได้แล้ว ตรวจไฟล์และส่งคำขอใหม่',
  timeout: 'หมดเวลารอคำตอบจากผู้ให้บริการ',
  invalid_output: 'ผู้ให้บริการส่งผลลัพธ์ไม่สมบูรณ์',
  invalid_edit_proposal: 'ข้อเสนอแก้ไขอยู่นอกขอบเขตหรือยืนยันการเขียนสำเนาไม่ได้',
}

export function CloudReviewResult({ worker, result }: { worker: string; result: Record<string, unknown> }) {
  const provider = worker === 'codex' ? 'Codex' : 'Claude Code'
  const details = record(result.details)
  const answer = details?.answer
  if (result.status === 'succeeded' && details?.mode === 'propose_edit') {
    const changes = Array.isArray(details.changes) ? details.changes.length : 0
    return <p>{provider} · {changes ? `เสนอแก้ไข ${changes} ไฟล์ในสำเนา ดูข้อเสนอในรายละเอียดงาน` : 'ไม่มีข้อเสนอแก้ไข'}</p>
  }
  if (result.status === 'succeeded' && typeof answer === 'string') {
    return <div><p>{provider}</p><pre>{answer.slice(0, 16_384)}</pre></div>
  }
  if (result.status === 'cancelled') return null
  const message = typeof result.error_code === 'string' ? cloudErrors[result.error_code] : undefined
  return <p>{provider} · {message ?? 'ทำงานไม่สำเร็จ'}</p>
}

const workflowLabels = new Map([
  ['get_system_status', 'อ่านสถานะเครื่อง'],
  ['read_downloads_controls', 'อ่านปุ่มและเมนูใน Downloads'],
  ['list_project_files', 'ตรวจรายการไฟล์ที่รากโครงการ'],
  ['verify_browser_shell', 'ตรวจหน้าจับคู่ AURA ในเบราว์เซอร์ออฟไลน์'],
  ['open_downloads', 'เปิด Downloads'],
])

export const workflowStepLabel = (operation: unknown) =>
  typeof operation === 'string' ? workflowLabels.get(operation) : undefined

export function VerifiedWorkflowResult({ result }: { result: Record<string, unknown> }) {
  const details = record(result.details)
  const steps = details?.workflow_steps
  if (!Array.isArray(steps)) return null
  return <div>
    {steps.length > 0 && <ol>{steps.slice(0, 3).map((raw, index) => {
      const step = record(raw)
      const label = workflowStepLabel(step?.operation)
      if (!label) return null
      const status = step?.error === 'explorer_unconfirmed'
        ? 'ยืนยันผลไม่ได้ ตรวจที่เครื่องโฮสต์ก่อนลองอีกครั้ง'
        : step?.verified === true ? 'ผ่าน' : 'ตรวจไม่ผ่าน'
      return <li key={index}>{label} · {status}</li>
    })}</ol>}
    {details?.skill === 'downloads-workflow-v1' && result.status === 'succeeded' &&
      <p>บันทึกเวิร์กโฟลว์ที่ตรวจผ่านแล้ว ใช้ “รันเวิร์กโฟลว์ Downloads ที่ยืนยันแล้ว” เพื่อขออนุมัติรอบใหม่</p>}
    {result.error_code === 'workflow_scope_unavailable' && <p>ขอบเขตหรือการอนุมัติเดิมใช้ไม่ได้</p>}
  </div>
}

/** Read tool outputs defensively; anything unrecognised is reported, never guessed. */
export function parseToolOutputs(result: Record<string, unknown> | null): ToolOutput[] {
  const steps = record(result?.details)?.steps
  if (!Array.isArray(steps)) return []
  return steps.flatMap((step): ToolOutput[] => {
    const item = record(step)
    const output = record(item?.output)
    const tool = typeof item?.tool === 'string' ? item.tool : ''
    if (!output) return [{ kind: 'unknown', tool }]
    if (tool === 'get_system_status') {
      const total = num(output.ram_total_bytes)
      const free = num(output.ram_available_bytes)
      const gpus = Array.isArray(output.nvidia_gpus) ? output.nvidia_gpus.flatMap((gpu): Gpu[] => {
        const row = record(gpu)
        return row ? [{
          index: num(row.index) ?? 0, utilization: num(row.utilization_percent),
          memoryUsedMib: num(row.memory_used_mib), memoryTotalMib: num(row.memory_total_mib),
        }] : []
      }) : null
      const battery = record(output.battery)
      return [{
        kind: 'status', cpu: num(output.cpu_percent),
        ramUsed: total !== null && free !== null ? total - free : null, ramTotal: total,
        gpus, battery: num(battery?.percent),
        plugged: typeof battery?.power_plugged === 'boolean' ? battery.power_plugged : null,
      }]
    }
    if (tool === 'list_project_files' && Array.isArray(output.entries)) {
      return [{
        kind: 'files', truncated: output.truncated === true,
        entries: output.entries.flatMap(entry => {
          const row = record(entry)
          return row && typeof row.name === 'string' ? [{ name: row.name, directory: row.kind === 'directory' }] : []
        }),
      }]
    }
    if (tool === 'read_downloads_controls' && typeof output.status === 'string' && Array.isArray(output.controls)) {
      return [{
        kind: 'downloads', status: output.status, truncated: output.truncated === true,
        controls: output.controls.slice(0, 48).flatMap(control => {
          const row = record(control)
          return row && typeof row.role === 'string' && typeof row.name === 'string'
            ? [{ role: row.role, name: row.name }] : []
        }),
      }]
    }
    if (tool === 'project_terminal' && typeof output.stdout === 'string') {
      return [{
        kind: 'terminal', stdout: output.stdout.slice(0, 4096),
        exitCode: num(output.exit_code), truncated: output.truncated === true,
      }]
    }
    if (tool === 'explorer' && typeof output.status === 'string') {
      return [{ kind: 'explorer', status: output.status }]
    }
    return [{ kind: 'unknown', tool }]
  })
}

const gib = (bytes: number) => (bytes / 1024 ** 3).toFixed(1)
const pct = (value: number | null) => value === null ? 'ไม่ทราบ' : `${Math.round(value)}%`

function Meter({ label, value, detail }: { label: string; value: number | null; detail?: string }) {
  return <div className="rm">
    <div className="lab"><span>{label}</span><b>{pct(value)}{detail ? ` · ${detail}` : ''}</b></div>
    <Bar value={value} label={label} hot={value !== null && value >= 90} />
  </div>
}

export function ToolOutputView({ output }: { output: ToolOutput }) {
  if (output.kind === 'unknown') return <p>งานเสร็จแล้ว แต่ไม่รู้จักรูปแบบผลลัพธ์ ดูรายละเอียดในหน้างาน</p>
  if (output.kind === 'explorer') {
    const messages = new Map([
      ['opened', 'ตรวจยืนยันแล้วว่าเปิด Downloads ใน File Explorer'],
      ['already_open', 'Downloads เปิดอยู่แล้ว'],
      ['minimized', 'ตรวจยืนยันแล้วว่าย่อหน้าต่าง Downloads สำเร็จ'],
      ['target_changed', 'เป้าหมายเปลี่ยนหรือหาไม่พบ ส่งคำขอใหม่เพื่ออนุมัติอีกครั้ง'],
      ['revoked', 'สิทธิ์ควบคุมถูกยกเลิกก่อนยืนยันผล'],
      ['unconfirmed', 'ยืนยันผลจากหน้าต่างไม่ได้ ตรวจที่เครื่องโฮสต์ก่อนลองอีกครั้ง'],
    ])
    return <p>{messages.get(output.status) ?? 'ดำเนินการกับ File Explorer ไม่สำเร็จ'}</p>
  }
  if (output.kind === 'terminal') return <div>
    <p>ผลตรวจ syntax Python{output.exitCode !== null && ` · รหัสออก ${output.exitCode}`}</p>
    {output.stdout && <pre>{output.stdout}</pre>}
    {output.truncated && <p className="muted">ผลลัพธ์เกินขนาดที่แสดงได้</p>}
  </div>
  if (output.kind === 'files') return <div>
    {output.entries.length === 0 ? <p>โฟลเดอร์ว่าง</p>
      : <ul className="files">{output.entries.map(entry => <li key={entry.name}>{entry.name}{entry.directory ? '/' : ''}</li>)}</ul>}
    {output.truncated && <p className="muted">แสดงเฉพาะส่วนแรกของรายการ</p>}
  </div>
  if (output.kind === 'downloads') {
    if (output.status === 'not_found') return <p>เปิดหน้าต่าง Downloads ใน File Explorer หนึ่งหน้าต่าง แล้วลองอีกครั้ง</p>
    if (output.status === 'not_enabled') return <p>เปิด Desktop Helper พร้อมตัวเลือก <code>--enable-chat-downloads</code> ที่เครื่องโฮสต์</p>
    if (output.status !== 'ok') return <p>ติดต่อ Desktop Helper เพื่ออ่าน Downloads ไม่ได้ ลองตรวจว่าตัวช่วยเปิดอยู่</p>
    return <div>
      <p>ปุ่มและเมนูใน Downloads</p>
      {output.controls.length === 0 ? <p>ตัวช่วยไม่พบปุ่มหรือเมนูที่รายงานได้</p>
        : <ul className="files">{output.controls.map(control =>
          <li key={control.role + ':' + control.name}>{control.role === 'button' ? 'ปุ่ม' : 'เมนู'} · {control.name}</li>)}</ul>}
      {output.truncated && <p className="muted">แสดงเฉพาะส่วนที่อ่านได้ในขอบเขตที่กำหนด</p>}
    </div>
  }
  const ram = output.ramTotal !== null && output.ramUsed !== null
    ? { value: output.ramUsed / output.ramTotal * 100, detail: `${gib(output.ramUsed)}/${gib(output.ramTotal)} GB` } : null
  return <div className="rms">
    <Meter label="CPU" value={output.cpu} />
    <Meter label="RAM" value={ram?.value ?? null} detail={ram?.detail} />
    {output.gpus === null ? <Meter label="GPU" value={null} />
      : output.gpus.map(gpu => <Meter key={gpu.index} label={`GPU ${gpu.index}`} value={gpu.utilization}
        detail={gpu.memoryUsedMib !== null && gpu.memoryTotalMib !== null ? `VRAM ${gpu.memoryUsedMib}/${gpu.memoryTotalMib} MiB` : undefined} />)}
    {output.battery !== null && <p className="muted">แบตเตอรี่ {Math.round(output.battery)}%{output.plugged === null ? '' : output.plugged ? ' (เสียบสายอยู่)' : ' (ใช้แบตเตอรี่)'}</p>}
  </div>
}
