import { useEffect, useState } from 'react'
import type { AuraApi } from '../api'

export type WorkerHealth = 'available' | 'unavailable' | 'unknown' | 'disabled' | 'auth_required' | 'rate_limited'
export interface WorkerSnapshot {
  id: string
  availability: WorkerHealth
  mock: boolean
  quota: 'known' | 'estimated' | 'unknown'
}
export interface NvidiaGpu {
  index: number
  utilization_percent: number | null
  memory_total_mib: number | null
  memory_used_mib: number | null
}
export interface Metrics {
  cpu_percent: number | null
  ram_total_bytes: number | null
  ram_available_bytes: number | null
  nvidia_gpus: NvidiaGpu[] | null
}
export interface SettingsSnapshot {
  model: string
  workspaces: { id: string; name: string }[]
  cli_health: Record<string, WorkerHealth>
  chat_cli_workers?: string[]
}

export const unknown = 'ไม่ทราบ'
export const healthLabels: Record<WorkerHealth, string> = {
  available: 'พร้อมใช้งาน', disabled: 'ปิดใช้งาน', unavailable: 'ไม่พร้อมใช้งาน',
  unknown, auth_required: 'ต้องลงชื่อเข้าใช้', rate_limited: 'ถูกจำกัดอัตราการใช้งาน',
}
export const quotaLabels = { known: 'ทราบ', estimated: 'ประมาณการ', unknown }
export const workerNames: Record<string, string> = {
  ollama: 'Ollama', local_tools: 'เครื่องมือในเครื่อง', mock: 'Mock Worker',
  codex: 'Codex CLI', claude: 'Claude Code',
}

export function useSnapshot<T>(api: AuraApi, path: `/${string}`) {
  const [data, setData] = useState<T>()
  const [loading, setLoading] = useState(true)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    void api.get<T>(path, controller.signal).then(
      result => {
        if (!controller.signal.aborted) {
          setData(result)
          setFailed(false)
        }
      },
      () => {
        if (!controller.signal.aborted) {
          setData(undefined)
          setFailed(true)
        }
      },
    ).finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [api, path, attempt])

  return { data, loading, failed, refresh: () => {
    setLoading(true)
    setAttempt(value => value + 1)
  } }
}
