import { Bar } from './ui'

interface Gpu { index: number; utilization: number | null; memoryUsedMib: number | null; memoryTotalMib: number | null }
export type ToolOutput =
  | { kind: 'status'; cpu: number | null; ramUsed: number | null; ramTotal: number | null; gpus: Gpu[] | null; battery: number | null; plugged: boolean | null }
  | { kind: 'files'; entries: { name: string; directory: boolean }[]; truncated: boolean }
  | { kind: 'unknown'; tool: string }

const record = (value: unknown): Record<string, unknown> | null =>
  typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : null
const num = (value: unknown): number | null => typeof value === 'number' && Number.isFinite(value) ? value : null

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
  if (output.kind === 'files') return <div>
    {output.entries.length === 0 ? <p>โฟลเดอร์ว่าง</p>
      : <ul className="files">{output.entries.map(entry => <li key={entry.name}>{entry.name}{entry.directory ? '/' : ''}</li>)}</ul>}
    {output.truncated && <p className="muted">แสดงเฉพาะส่วนแรกของรายการ</p>}
  </div>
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
