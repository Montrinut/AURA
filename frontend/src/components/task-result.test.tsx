import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { CloudReviewResult, ToolOutputView, VerifiedWorkflowResult, parseToolOutputs } from './task-result'

const status = {
  details: { steps: [{ tool: 'get_system_status', output: {
    cpu_percent: 18.3, ram_total_bytes: 16 * 1024 ** 3, ram_available_bytes: 4 * 1024 ** 3,
    nvidia_gpus: [{ index: 0, utilization_percent: 85, memory_total_mib: 4096, memory_used_mib: 1511 }],
    battery: { percent: 37, power_plugged: false },
  } }] },
}

describe('task result view', () => {
  it('shows workflow checks and exposes reuse only on verified success', () => {
    const details = {
      skill: 'downloads-workflow-v1',
      workflow_steps: [{ operation: 'verify_browser_shell', verified: false }],
    }
    const failed = renderToStaticMarkup(<VerifiedWorkflowResult result={{ status: 'failed', details }} />)
    expect(failed).toContain('ตรวจหน้าจับคู่ AURA ในเบราว์เซอร์ออฟไลน์')
    expect(failed).toContain('ตรวจไม่ผ่าน')
    expect(failed).not.toContain('บันทึกเวิร์กโฟลว์')
    const unconfirmed = renderToStaticMarkup(<VerifiedWorkflowResult result={{ status: 'failed', details: {
      workflow_steps: [{ operation: 'open_downloads', verified: false, error: 'explorer_unconfirmed' }],
    } }} />)
    expect(unconfirmed).toContain('ยืนยันผลไม่ได้ ตรวจที่เครื่องโฮสต์')
    const succeeded = renderToStaticMarkup(<VerifiedWorkflowResult result={{ status: 'succeeded', details: {
      ...details, workflow_steps: [{ operation: 'open_downloads', verified: true }],
    } }} />)
    expect(succeeded).toContain('บันทึกเวิร์กโฟลว์')
  })
  it('distinguishes a verified Explorer action from an unconfirmed result', () => {
    const render = (status: string) => renderToStaticMarkup(<ToolOutputView output={parseToolOutputs({
      details: { steps: [{ tool: 'explorer', output: { status } }] },
    })[0]!} />)
    expect(render('minimized')).toContain('ย่อหน้าต่าง Downloads สำเร็จ')
    expect(render('unconfirmed')).toContain('ยืนยันผลจากหน้าต่างไม่ได้')
  })
  it('shows the selected CLI result as text and localizes provider failures', () => {
    const answer = renderToStaticMarkup(<CloudReviewResult worker="codex" result={{
      status: 'succeeded', details: { answer: '<img src=x onerror=alert(1)>' },
    }} />)
    expect(answer).toContain('Codex')
    expect(answer).toContain('&lt;img')
    const failure = renderToStaticMarkup(<CloudReviewResult worker="claude" result={{
      status: 'failed', error_code: 'rate_limited', summary: 'raw provider response',
    }} />)
    expect(failure).toContain('Claude Code')
    expect(failure).toContain('ผู้ให้บริการจำกัดอัตราการใช้งาน')
    expect(failure).not.toContain('raw provider response')
  })
  it('reports a staged CLI proposal as a change in a copy', () => {
    const result = renderToStaticMarkup(<CloudReviewResult worker="claude" result={{
      status: 'succeeded', details: { mode: 'propose_edit', changes: [{ path: 'a.py' }] },
    }} />)
    expect(result).toContain('Claude Code')
    expect(result).toContain('เสนอแก้ไข 1 ไฟล์ในสำเนา')
  })
  it('renders bounded Terminal diagnostics as text, including a failed exit code', () => {
    const [output] = parseToolOutputs({ details: { steps: [{
      tool: 'project_terminal', output: {
        stdout: '<script>alert(1)</script>\ninvalid Python syntax',
        exit_code: 1, truncated: true,
      },
    }] } })
    const html = renderToStaticMarkup(<ToolOutputView output={output!} />)
    expect(html).toContain('&lt;script&gt;')
    expect(html).toContain('รหัสออก 1')
    expect(html).toContain('ผลลัพธ์เกินขนาดที่แสดงได้')
  })
  it('shows Downloads commands and the host opt-in message', () => {
    const parse = (status: string) => parseToolOutputs({ details: { steps: [{
      tool: 'read_downloads_controls', output: { status, controls: [{ role: 'button', name: 'Sort' }], truncated: false },
    }] } })[0]!
    expect(renderToStaticMarkup(<ToolOutputView output={parse('ok')} />)).toContain('ปุ่ม · Sort')
    expect(renderToStaticMarkup(<ToolOutputView output={parse('not_enabled')} />)).toContain('--enable-chat-downloads')
  })
  it('shows CPU, RAM and GPU as meters with real values', () => {
    const html = ToolOutputView({ output: parseToolOutputs(status)[0]! })
    const text = renderToStaticMarkup(html)
    expect(text).toContain('CPU')
    expect(text).toContain('18%')
    expect(text).toContain('12.0/16.0 GB')
    expect(text).toContain('VRAM 1511/4096 MiB')
    expect(text.match(/role="meter"/g)).toHaveLength(3)
  })

  it('marks missing readings unknown instead of zero', () => {
    const [output] = parseToolOutputs({ details: { steps: [{ tool: 'get_system_status', output: {
      cpu_percent: null, ram_total_bytes: null, ram_available_bytes: null, nvidia_gpus: null,
    } }] } })
    const text = renderToStaticMarkup(ToolOutputView({ output: output! }))
    expect(text).toContain('ไม่ทราบ')
    expect(text).not.toContain('role="meter"')
  })

  it('lists project entries and reports unrecognised output honestly', () => {
    const files = parseToolOutputs({ details: { steps: [{ tool: 'list_project_files', output: {
      entries: [{ name: 'src', kind: 'directory' }, { name: 'a.txt', kind: 'file' }], truncated: true,
    } }] } })
    const text = renderToStaticMarkup(ToolOutputView({ output: files[0]! }))
    expect(text).toContain('src/')
    expect(text).toContain('a.txt')
    expect(text).toContain('แสดงเฉพาะส่วนแรก')
    expect(parseToolOutputs({ details: { steps: [{ tool: 'other', output: {} }] } })[0]).toEqual({ kind: 'unknown', tool: 'other' })
    expect(parseToolOutputs(null)).toEqual([])
  })
})
