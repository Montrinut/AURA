import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { MetricsPanel, WorkersPanel } from './ResourcesPage'
import { SettingsOverview, SettingsPage } from './SettingsPage'
import type { AuraApi } from '../api'

test('renders a real zero and keeps absent GPU and VRAM unknown', () => {
  const markup = renderToStaticMarkup(<MetricsPanel data={{
    cpu_percent: 0, ram_total_bytes: 8 * 1024 ** 3, ram_available_bytes: 2 * 1024 ** 3,
    nvidia_gpus: null,
  }} />)
  expect(markup).toContain('0%')
  expect(markup).toContain('6 / 8 GiB')
  expect(markup.match(/ไม่ทราบ/g)).toHaveLength(2)
  expect(markup.match(/role="meter"/g)).toHaveLength(2)
})

test('preserves partial GPU readings without inventing a VRAM value', () => {
  const markup = renderToStaticMarkup(<MetricsPanel data={{
    cpu_percent: null, ram_total_bytes: null, ram_available_bytes: null,
    nvidia_gpus: [{ index: 0, utilization_percent: 25, memory_total_mib: 4096, memory_used_mib: null }],
  }} />)
  expect(markup).toContain('NVIDIA GPU 0')
  expect(markup).toContain('25%')
  expect(markup).not.toContain('GiB')
  expect(markup.match(/role="meter"/g)).toHaveLength(1)
})

test('labels the mock worker and does not substitute an unknown quota', () => {
  const markup = renderToStaticMarkup(<WorkersPanel data={[
    { id: 'mock', availability: 'available', mock: true, quota: 'unknown' },
    { id: 'codex', availability: 'disabled', mock: false, quota: 'estimated' },
  ]} />)
  expect(markup).toContain('จำลอง')
  expect(markup).toContain('โควตา ไม่ทราบ')
  expect(markup).toContain('โควตา ประมาณการ')
  expect(markup).toContain('ปิดใช้งาน')
})

test('renders registered workspace names and leaves unobserved CLI health unknown', () => {
  const markup = renderToStaticMarkup(<SettingsOverview data={{
    model: 'example:tag', workspaces: [{ id: 'fixture', name: 'Example workspace' }],
    cli_health: { codex: 'unknown', claude: 'unknown' },
  }} />)
  expect(markup).toContain('Example workspace')
  expect(markup).toContain('example:tag')
  expect(markup.match(/ไม่ทราบ/g)).toHaveLength(2)
})

test('settings always offers the emergency stop before any desktop state is known', () => {
  const markup = renderToStaticMarkup(<SettingsPage api={{} as AuraApi} />)
  expect(markup).toContain('หยุดการควบคุมฉุกเฉิน')
})
