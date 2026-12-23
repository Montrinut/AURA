import { ApiError } from '../api'

export interface TaskEvent {
  id: string
  type: string
  data: Record<string, unknown>
}

export type Connection = 'connecting' | 'live' | 'reconnecting' | 'closed' | 'failed'

function parseFrame(frame: string): TaskEvent | undefined {
  let id = ''
  let type = ''
  const data: string[] = []
  for (const line of frame.split(/\r?\n/)) {
    if (line.startsWith('id:')) id = line.slice(3).trim()
    if (line.startsWith('event:')) type = line.slice(6).trim()
    if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
  }
  if (!/^[0-9]{1,19}$/.test(id) || BigInt(id) > 9223372036854775807n || !type || !data.length) return
  try {
    const value: unknown = JSON.parse(data.join('\n'))
    if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
      return { id, type, data: value as Record<string, unknown> }
    }
  } catch {
    // Ignore malformed frames. A valid later event can still advance the cursor.
  }
}

async function consumeEvents(body: ReadableStream<Uint8Array>, accept: (event: TaskEvent) => void) {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) return
      buffer += decoder.decode(value, { stream: true })
      let separator = /\r?\n\r?\n/.exec(buffer)
      while (separator) {
        const event = parseFrame(buffer.slice(0, separator.index))
        if (event) accept(event)
        buffer = buffer.slice(separator.index + separator[0].length)
        separator = /\r?\n\r?\n/.exec(buffer)
      }
      if (buffer.length > 2 * 1024 * 1024) throw new Error('AURA event exceeds the buffer limit.')
    }
  } finally {
    try { await reader.cancel() } catch { /* The connection may already be closed. */ }
    reader.releaseLock()
  }
}

function reconnectDelay(signal: AbortSignal): Promise<void> {
  return new Promise(resolve => {
    if (signal.aborted) { resolve(); return }
    const timer = setTimeout(finish, 1000)
    function finish() {
      clearTimeout(timer)
      signal.removeEventListener('abort', finish)
      resolve()
    }
    signal.addEventListener('abort', finish, { once: true })
  })
}

export async function followTaskEvents(
  open: (cursor: string, signal: AbortSignal) => Promise<Response>,
  taskId: string,
  signal: AbortSignal,
  onEvent: (event: TaskEvent) => void,
  onConnection: (state: Connection) => void,
  wait = reconnectDelay,
  initialCursor = '',
) {
  let cursor = initialCursor
  onConnection('connecting')
  while (!signal.aborted) {
    try {
      const response = await open(cursor, signal)
      if (signal.aborted) return
      if (response.status === 204) {
        onConnection('closed')
        return
      }
      if (!response.ok) throw new ApiError(response.status)
      if (!response.body || !response.headers.get('Content-Type')?.startsWith('text/event-stream')) {
        onConnection('failed')
        return
      }
      onConnection('live')
      await consumeEvents(response.body, event => {
        if (signal.aborted || event.data.task_id !== taskId || BigInt(event.id) <= BigInt(cursor || '0')) return
        cursor = event.id
        onEvent(event)
      })
    } catch (error) {
      if (error instanceof ApiError && [401, 403, 404, 422].includes(error.status)) {
        if (!signal.aborted) onConnection('failed')
        return
      }
    }
    if (!signal.aborted) {
      onConnection('reconnecting')
      await wait(signal)
    }
  }
}
