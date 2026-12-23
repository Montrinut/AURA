import { expect, test, vi } from 'vitest'
import { AuraApi } from '../api'
import { uniqueTasks, type TaskSummary } from './task-data'
import { followTaskEvents } from './task-stream'

function stream(chunks: string[]) {
  return new Response(new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(new TextEncoder().encode(chunk))
      controller.close()
    },
  }), { headers: { 'Content-Type': 'text/event-stream; charset=utf-8' } })
}

function frame(id: string, state = 'RUNNING', taskId = 'test-task') {
  return `id: ${id}\r\nevent: task.updated\r\ndata: {"task_id":"${taskId}","state":"${state}"}\r\n\r\n`
}

test('resumes a broken stream with Last-Event-ID and delivers each event once', async () => {
  const first = frame('9007199254740993')
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(stream([first.slice(0, -1), first.slice(-1), ': keep-alive\n\n']))
    .mockRejectedValueOnce(new TypeError('fixture: interrupted connection'))
    .mockResolvedValueOnce(stream([
      frame('9007199254740993'),
      frame('9007199254740994', 'RUNNING', 'other-task'),
      frame('9007199254740995', 'SUCCEEDED'),
    ]))
    .mockResolvedValueOnce(new Response(null, { status: 204 }))
  const api = new AuraApi(vi.fn(), fetcher)
  const accept = vi.fn()
  const connection = vi.fn()
  await followTaskEvents((cursor, signal) => api.taskEvents('test-task', cursor, signal),
    'test-task', new AbortController().signal, accept, connection, async () => {})
  expect(accept.mock.calls.map(([event]) => event.id)).toEqual(['9007199254740993', '9007199254740995'])
  expect(fetcher.mock.calls.map(([, init]) => new Headers(init?.headers).get('Last-Event-ID')))
    .toEqual([null, '9007199254740993', '9007199254740993', '9007199254740995'])
  expect(connection).toHaveBeenCalledWith('reconnecting')
  expect(connection).toHaveBeenLastCalledWith('closed')
})

test('an unauthorized stream expires the paired session and stops retries', async () => {
  const fetcher = vi.fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json({ csrf_token: 'fixture-csrf' }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
  const expire = vi.fn()
  const api = new AuraApi(expire, fetcher)
  await api.restoreSession()
  const status = vi.fn()
  const delay = vi.fn(async () => {})
  await followTaskEvents((cursor, signal) => api.taskEvents('test-task', cursor, signal),
    'test-task', new AbortController().signal, vi.fn(), status, delay)
  expect(expire).toHaveBeenCalledOnce()
  expect(delay).not.toHaveBeenCalled()
  expect(status).toHaveBeenLastCalledWith('failed')
})

test('keeps one task per ID while accepting the latest copy', () => {
  const task: TaskSummary = {
    id: 'one', goal: 'A fixture-scoped task', state: 'RUNNING', requested_worker: 'mock',
    conversation_id: null, project_id: null, created_at: '2026-12-23T00:00:00Z', deadline: null,
  }
  expect(uniqueTasks([task, { ...task, id: 'two' }, { ...task, state: 'SUCCEEDED' }]))
    .toEqual([{ ...task, state: 'SUCCEEDED' }, { ...task, id: 'two' }])
})
