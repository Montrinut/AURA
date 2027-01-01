import { workerNames } from './dashboard-data'

export interface RouteEvidence {
  worker: string
  status: 'selected' | 'deferred' | 'denied' | 'approval_required'
  reasons: string[]
}

const titles = {
  selected: 'ตัวประมวลผลที่เลือก',
  deferred: 'พักงานไว้',
  denied: 'ไม่อนุญาตให้ส่งงาน',
  approval_required: 'รออนุมัติขอบเขต',
}

const reasons: Record<string, string> = {
  'Local hardware meets the inference reserves.': 'ทรัพยากรในเครื่องผ่านเกณฑ์สำหรับใช้โมเดล',
  'The requested read is supported by a local tool.': 'เครื่องมือในเครื่องรองรับคำขออ่านนี้',
  'An approved scope is required by policy.': 'ต้องอนุมัติขอบเขตก่อนเริ่มงาน',
  'The task dispatcher is unavailable.': 'ระบบรับงานยังไม่พร้อมใช้งาน',
  'An explicit provider and file scope are required.': 'ต้องเลือกผู้ให้บริการและระบุไฟล์ก่อน',
  'Policy denies the requested action.': 'นโยบายไม่อนุญาตให้ทำงานนี้',
  'Task data is local-only.': 'ข้อมูลใช้ได้เฉพาะบนเครื่องโฮสต์',
  'Worker requires sign-in.': 'ต้องลงชื่อเข้าใช้',
  'Worker is rate-limited.': 'ตัวประมวลผลถูกจำกัดอัตราการใช้งาน',
  'Worker is unavailable.': 'ตัวประมวลผลยังไม่พร้อมใช้งาน',
  'Worker is disabled.': 'ตัวประมวลผลถูกปิดใช้งาน',
  'Worker readiness is unknown.': 'ยังยืนยันความพร้อมของตัวประมวลผลไม่ได้',
  'No host observation is available.': 'ยังไม่มีข้อมูลทรัพยากรของเครื่องโฮสต์',
  'The host observation is stale.': 'ข้อมูลทรัพยากรของเครื่องโฮสต์เก่าเกินไป',
  'Battery charge is below the local model limit.': 'แบตเตอรี่ต่ำกว่าเกณฑ์สำหรับใช้โมเดล',
  'Worker has no free concurrency slots.': 'โมเดลกำลังใช้คิว GPU อยู่',
  'Insufficient CPU headroom.': 'CPU เหลือน้อยกว่าเกณฑ์',
  'Insufficient RAM headroom.': 'RAM เหลือน้อยกว่าเกณฑ์',
  'Insufficient VRAM headroom.': 'VRAM เหลือน้อยกว่าเกณฑ์',
  'Available CPU is unknown.': 'ยังไม่ทราบ CPU ที่เหลือ',
  'Available RAM is unknown.': 'ยังไม่ทราบ RAM ที่เหลือ',
  'Available VRAM is unknown.': 'ยังไม่ทราบ VRAM ที่เหลือ',
}

export function RouteDetails({ route }: { route: RouteEvidence }) {
  const worker = workerNames[route.worker] ?? ({
    cloud: 'ผู้ให้บริการภายนอก', project_terminal: 'Terminal', explorer: 'File Explorer',
    verified_workflow: 'เวิร์กโฟลว์ Downloads',
  } as Record<string, string>)[route.worker] ?? route.worker
  return <details className="res" open={route.status !== 'selected'}>
    <summary>{titles[route.status]} · {worker}</summary>
    <ul>{route.reasons.map(reason => <li key={reason}>{reasons[reason] ?? reason}</li>)}</ul>
  </details>
}
