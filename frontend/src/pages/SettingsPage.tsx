import type { AuraApi } from '../api'
import { healthLabels, unknown, useSnapshot, workerNames, type SettingsSnapshot } from './dashboard-data'

export function SettingsOverview({ data }: { data?: SettingsSnapshot }) {
  return <>
    <section className="panel workspace-panel" aria-labelledby="host-settings-title">
      <h2 id="host-settings-title">การตั้งค่าเครื่องโฮสต์</h2>
      <dl className="scope-metadata"><dt>โมเดล Ollama</dt><dd>{data?.model || unknown}</dd></dl>
    </section>
    <section className="panel workspace-panel" aria-labelledby="workspaces-title">
      <h2 id="workspaces-title">เวิร์กสเปซที่อนุญาต</h2>
      {!data ? <p className="muted">{unknown}</p> : data.workspaces.length === 0
        ? <p className="muted">ยังไม่มีเวิร์กสเปซที่ลงทะเบียน</p>
        : <ul className="dashboard-list">{data.workspaces.map(workspace => <li key={workspace.id}>{workspace.name}</li>)}</ul>}
    </section>
    <section className="panel workspace-panel" aria-labelledby="cli-title">
      <h2 id="cli-title">สถานะ CLI</h2>
      <ul className="dashboard-list">{['codex', 'claude'].map(id => <li key={id}>
        <strong>{workerNames[id]}</strong>
        <span className="state-badge">{healthLabels[data?.cli_health[id] ?? 'unknown'] ?? unknown}</span>
      </li>)}</ul>
    </section>
  </>
}

export function SettingsPage({ api }: { api: AuraApi }) {
  const { data, failed, loading, refresh } = useSnapshot<SettingsSnapshot>(api, '/settings')
  return <div className="screen-stack">
    <div className="screen-toolbar">
      {loading && <p role="status" className="muted">กำลังโหลดการตั้งค่า…</p>}
      <button className="secondary-button" onClick={refresh} disabled={loading}>อัปเดตข้อมูล</button>
    </div>
    {failed && <p className="feedback" role="alert">โหลดการตั้งค่าไม่ได้ ลองอัปเดตอีกครั้ง</p>}
    <SettingsOverview data={data} />
  </div>
}
