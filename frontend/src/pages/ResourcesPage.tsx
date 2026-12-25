import { Fragment } from 'react'
import type { AuraApi } from '../api'
import { Icon } from '../components/icons'
import { Badge, Bar, Note, Skeleton, type Tone } from '../components/ui'
import { healthLabels, quotaLabels, unknown, useSnapshot, workerNames, type Metrics, type WorkerSnapshot } from './dashboard-data'

const units = new Intl.NumberFormat('th-TH', { maximumFractionDigits: 1 })
const gibibyte = 1024 ** 3

function nonnegative(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

function percentage(value: number | null | undefined): number | null {
  return nonnegative(value) && value <= 100 ? value : null
}

function MemoryReading({ label, used, total }: { label: string; used: number | null; total: number | null }) {
  const valid = nonnegative(used) && nonnegative(total) && total > 0 && used <= total
  return <Metric label={label} value={valid ? 100 * used / total : null}
    detail={valid ? `${units.format(used)} / ${units.format(total)} GiB` : undefined} />
}

function Metric({ label, value, detail }: { label: string; value: number | null; detail?: string }) {
  return <div className="meter">
    <div className="lab">
      <span>{label}</span>
      {value === null
        ? <strong className="na">{unknown}</strong>
        : detail
          ? <strong>{detail}</strong>
          : <strong>{`${units.format(value)}%`}</strong>}
    </div>
    <Bar value={value} label={label} hot={value !== null && value >= 90} />
  </div>
}

export function MetricsPanel({ data }: { data?: Metrics | null }) {
  const total = data?.ram_total_bytes
  const available = data?.ram_available_bytes
  const ramValid = nonnegative(total) && nonnegative(available) && available <= total
  return <section aria-labelledby="metrics-title">
    <h2 id="metrics-title">ทรัพยากรเครื่องโฮสต์</h2>
    <div>
      <Metric label="CPU" value={percentage(data?.cpu_percent)} />
      <MemoryReading label="RAM" used={ramValid ? (total - available) / gibibyte : null}
        total={ramValid ? total / gibibyte : null} />
      {data?.nvidia_gpus?.length ? data.nvidia_gpus.map(gpu => {
        const label = `NVIDIA GPU ${gpu.index}`
        return <Fragment key={gpu.index}>
          <Metric label={label} value={percentage(gpu.utilization_percent)} />
          <MemoryReading label={`VRAM · ${label}`}
            used={nonnegative(gpu.memory_used_mib) ? gpu.memory_used_mib / 1024 : null}
            total={nonnegative(gpu.memory_total_mib) ? gpu.memory_total_mib / 1024 : null} />
        </Fragment>
      }) : <>
        <Metric label="GPU" value={null} />
        <MemoryReading label="VRAM" used={null} total={null} />
      </>}
    </div>
  </section>
}

const healthTone: Record<string, Tone> = {
  available: 'ok', disabled: 'off', unavailable: 'bad', unknown: 'idle', auth_required: 'need', rate_limited: 'need',
}

export function WorkersPanel({ data }: { data?: WorkerSnapshot[] }) {
  return <section aria-labelledby="workers-title">
    <h2 id="workers-title">สถานะตัวประมวลผล</h2>
    {!data?.length ? <p className="muted">สถานะ {unknown}</p> : <ul className="list">
      {data.map(worker => <li key={worker.id}>
        <div>
          <b>{workerNames[worker.id] ?? worker.id}{worker.mock && <Badge tone="mock">จำลอง</Badge>}</b>
          <p className="dim">โควตา {quotaLabels[worker.quota] ?? unknown}</p>
        </div>
        <Badge tone={healthTone[worker.availability] ?? 'idle'}>{healthLabels[worker.availability] ?? unknown}</Badge>
      </li>)}
    </ul>}
  </section>
}

export function ResourcesPage({ api }: { api: AuraApi }) {
  const metrics = useSnapshot<Metrics | null>(api, '/system/metrics')
  const workers = useSnapshot<WorkerSnapshot[]>(api, '/workers')
  const loading = metrics.loading || workers.loading
  const first = loading && metrics.data === undefined && workers.data === undefined
  return <div className="stack in">
    <div className="toolbar">
      <button className="btn" disabled={loading} onClick={() => {
        metrics.refresh()
        workers.refresh()
      }}><Icon name="refresh" />อัปเดตข้อมูล</button>
      {loading && <span className="ld" role="status">กำลังโหลดข้อมูลเครื่องโฮสต์…</span>}
    </div>
    {(metrics.failed || workers.failed) &&
      <Note tone="bad" role="alert">โหลดข้อมูลบางส่วนไม่ได้ ลองอัปเดตอีกครั้ง</Note>}
    {first ? <div className="duo"><Skeleton lines={4} /><Skeleton lines={3} /></div>
      : <div className={`duo${loading ? ' refreshing' : ''}`}>
        <section className="card"><MetricsPanel data={metrics.data} /></section>
        <section className="card"><WorkersPanel data={workers.data} /></section>
      </div>}
  </div>
}
