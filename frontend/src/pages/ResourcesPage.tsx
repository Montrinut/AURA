import { Fragment } from 'react'
import type { AuraApi } from '../api'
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
  return <div className="metric">
    <dt>{label}</dt>
    <dd>
      <span className={value === null ? 'muted' : 'metric-value'}>
        {value === null ? unknown : detail ?? `${units.format(value)}%`}
      </span>
      {value !== null && <meter min={0} max={100} value={value}
        aria-label={label} aria-valuetext={`${units.format(value)}%`} />}
    </dd>
  </div>
}

export function MetricsPanel({ data }: { data?: Metrics | null }) {
  const total = data?.ram_total_bytes
  const available = data?.ram_available_bytes
  const ramValid = nonnegative(total) && nonnegative(available) && available <= total
  return <section className="panel workspace-panel" aria-labelledby="metrics-title">
    <h2 id="metrics-title">ทรัพยากรเครื่องโฮสต์</h2>
    <dl className="metric-grid">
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
    </dl>
  </section>
}

export function WorkersPanel({ data }: { data?: WorkerSnapshot[] }) {
  return <section className="panel workspace-panel" aria-labelledby="workers-title">
    <h2 id="workers-title">สถานะตัวประมวลผล</h2>
    {!data?.length ? <p className="muted">สถานะ {unknown}</p> : <ul className="dashboard-list">
      {data.map(worker => <li key={worker.id}>
        <div>
          <strong>{workerNames[worker.id] ?? worker.id}</strong>
          {worker.mock && <span className="state-badge mock-badge">จำลอง</span>}
          <p className="muted">โควตา {quotaLabels[worker.quota] ?? unknown}</p>
        </div>
        <span className="state-badge">{healthLabels[worker.availability] ?? unknown}</span>
      </li>)}
    </ul>}
  </section>
}

export function ResourcesPage({ api }: { api: AuraApi }) {
  const metrics = useSnapshot<Metrics | null>(api, '/system/metrics')
  const workers = useSnapshot<WorkerSnapshot[]>(api, '/workers')
  const loading = metrics.loading || workers.loading
  return <div className="screen-stack">
    <div className="screen-toolbar">
      {loading && <p role="status" className="muted">กำลังโหลดข้อมูลเครื่องโฮสต์…</p>}
      <button className="secondary-button" disabled={loading} onClick={() => {
        metrics.refresh()
        workers.refresh()
      }}>อัปเดตข้อมูล</button>
    </div>
    {(metrics.failed || workers.failed) &&
      <p role="alert" className="feedback">โหลดข้อมูลบางส่วนไม่ได้ ลองอัปเดตอีกครั้ง</p>}
    <MetricsPanel data={metrics.data} />
    <WorkersPanel data={workers.data} />
  </div>
}
