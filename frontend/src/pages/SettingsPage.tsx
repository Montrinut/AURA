import { useState } from 'react'
import type { AuraApi } from '../api'
import { Icon } from '../components/icons'
import { Badge, ConfirmDialog, Note, type Tone } from '../components/ui'
import { healthLabels, unknown, useSnapshot, workerNames, type SettingsSnapshot } from './dashboard-data'

const healthTone: Record<string, Tone> = {
  available: 'ok', disabled: 'off', unavailable: 'bad', unknown: 'idle', auth_required: 'need', rate_limited: 'need',
}

export function SettingsOverview({ data }: { data?: SettingsSnapshot }) {
  return <div className="duo">
    <section className="card" aria-labelledby="host-settings-title">
      <h2 id="host-settings-title">การตั้งค่าเครื่องโฮสต์</h2>
      <dl className="kv" style={{ marginTop: 12 }}><dt>โมเดล Ollama</dt><dd className="mono">{data?.model || unknown}</dd></dl>
    </section>
    <section className="card" aria-labelledby="workspaces-title">
      <h2 id="workspaces-title">เวิร์กสเปซที่อนุญาต</h2>
      {!data ? <p className="muted">{unknown}</p> : data.workspaces.length === 0
        ? <p className="muted">ยังไม่มีเวิร์กสเปซที่ลงทะเบียน</p>
        : <ul className="list" style={{ marginTop: 8 }}>{data.workspaces.map(workspace => <li key={workspace.id}>{workspace.name}</li>)}</ul>}
    </section>
    <section className="card" aria-labelledby="cli-title">
      <h2 id="cli-title">สถานะ CLI</h2>
      <ul className="list" style={{ marginTop: 8 }}>{['codex', 'claude'].map(id => <li key={id}>
        <div><b>{workerNames[id]}</b></div>
        <Badge tone={healthTone[data?.cli_health[id] ?? 'unknown'] ?? 'idle'}>
          {healthLabels[data?.cli_health[id] ?? 'unknown'] ?? unknown}
        </Badge>
      </li>)}</ul>
    </section>
  </div>
}

type StopStatus = 'stopped' | 'stopped_unconfirmed' | 'inactive'

export function SettingsPage({ api }: { api: AuraApi }) {
  const { data, failed, loading, refresh } = useSnapshot<SettingsSnapshot>(api, '/settings')
  const [confirming, setConfirming] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [stopResult, setStopResult] = useState<StopStatus | 'failed' | null>(null)
  async function stopDesktop() {
    setStopping(true)
    setStopResult(null)
    try {
      const result = await api.mutate<{ status: StopStatus }>('POST', '/desktop/stop')
      setStopResult(result.status)
    } catch {
      setStopResult('failed')
    } finally {
      setStopping(false)
      setConfirming(false)
    }
  }
  return <>
    <section className="halt" aria-labelledby="desktop-stop-title">
      <h2 id="desktop-stop-title"><Icon name="stop" />การควบคุมเดสก์ท็อป</h2>
      <p className="muted">ยกเลิกสิทธิ์ที่ AI ใช้ควบคุมเครื่องโฮสต์ทันที การเปิดสิทธิ์ทำได้ที่เครื่องโฮสต์เท่านั้น</p>
      <button className="btn stop" onClick={() => setConfirming(true)} disabled={stopping}>
        {stopping ? 'กำลังส่งคำสั่งหยุด…' : 'หยุดการควบคุมฉุกเฉิน'}
      </button>
      {stopResult === 'stopped' && <Note icon="check" role="status">ยกเลิกสิทธิ์ควบคุมเดสก์ท็อปแล้ว</Note>}
      {stopResult === 'stopped_unconfirmed' && <Note role="status">
        ยกเลิกสิทธิ์ควบคุมเดสก์ท็อปแล้ว คำสั่งเดิมอาจยังทำงานอยู่หรือยังยืนยันผลไม่ได้</Note>}
      {stopResult === 'inactive' && <Note role="status">ไม่มีตัวช่วยควบคุมที่เปิดใช้งาน</Note>}
      {stopResult === 'failed' && <Note tone="bad" role="alert">
        ยืนยันการหยุดไม่ได้ ให้ถือว่าการควบคุมยังทำงานอยู่ ลองใหม่หรือหยุดที่เครื่องโฮสต์</Note>}
    </section>
    {confirming && <ConfirmDialog title="หยุดการควบคุมเดสก์ท็อปทันที?" tone="stop"
      confirmLabel="ยืนยันหยุด" cancelLabel="ย้อนกลับ" busy={stopping}
      onCancel={() => setConfirming(false)} onConfirm={() => void stopDesktop()}>
      <p className="muted">สิทธิ์ควบคุมจะถูกยกเลิกจนกว่าจะเริ่มตัวช่วยใหม่ที่เครื่องโฮสต์</p>
    </ConfirmDialog>}
    <div className="toolbar">
      <button className="btn" onClick={refresh} disabled={loading}><Icon name="refresh" />อัปเดตข้อมูล</button>
      {loading && <span className="ld" role="status">กำลังโหลดการตั้งค่า…</span>}
    </div>
    {failed && <Note tone="bad" role="alert">โหลดการตั้งค่าไม่ได้ ลองอัปเดตอีกครั้ง</Note>}
    <SettingsOverview data={data} />
  </>
}
