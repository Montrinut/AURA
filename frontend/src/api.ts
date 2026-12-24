const API_PREFIX = '/api/v1'

type ApiPath = `/${string}`
type Mutation = 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`AURA request failed (HTTP ${status}).`)
    this.name = 'ApiError'
  }
}

function apiUrl(path: ApiPath): string {
  const origin = 'https://aura.invalid'
  const url = new URL(API_PREFIX + path, origin)
  if (url.origin !== origin || !url.pathname.startsWith(API_PREFIX + '/') || url.hash) {
    throw new TypeError('Use a same-origin AURA API path.')
  }
  return url.pathname + url.search
}

export class AuraApi {
  private session: { csrfToken: string } | null = null

  constructor(
    private readonly onSessionExpired: () => void,
    private readonly fetchRequest: typeof fetch = (...args) => fetch(...args),
  ) {}

  private async fetchResponse(
    path: ApiPath,
    method: 'GET' | Mutation,
    { body, signal, pairing = false, eventCursor }: {
      body?: unknown
      signal?: AbortSignal
      pairing?: boolean
      eventCursor?: string
    } = {},
  ): Promise<Response> {
    const headers = new Headers({ Accept: eventCursor === undefined ? 'application/json' : 'text/event-stream' })
    if (eventCursor) headers.set('Last-Event-ID', eventCursor)
    const session = this.session
    if (method !== 'GET' && !pairing) {
      if (!session) throw new ApiError(401)
      headers.set('X-CSRF-Token', session.csrfToken)
    }
    if (body !== undefined) headers.set('Content-Type', 'application/json')
    const response = await this.fetchRequest(apiUrl(path), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      signal,
    })
    if (!response.ok) {
      if (response.status === 401 && session && this.session === session && !pairing && !signal?.aborted) {
        this.session = null
        this.onSessionExpired()
      }
      throw new ApiError(response.status)
    }
    return response
  }

  private async recoverSession(path: ApiPath, code?: string, signal?: AbortSignal): Promise<void> {
    const previous = this.session
    const response = code === undefined
      ? await this.get<unknown>(path, signal)
      : await (await this.fetchResponse(path, 'POST', { body: { code }, pairing: true })).json() as unknown
    signal?.throwIfAborted()
    if (code === undefined && this.session !== previous) return
    if (
      typeof response !== 'object' || response === null ||
      !('csrf_token' in response) ||
      typeof response.csrf_token !== 'string' || !response.csrf_token.trim()
    ) {
      throw new Error('Invalid AURA session response.')
    }
    if (previous?.csrfToken !== response.csrf_token) {
      this.session = { csrfToken: response.csrf_token }
    }
  }

  restoreSession(signal?: AbortSignal): Promise<void> {
    return this.recoverSession('/auth/session', undefined, signal)
  }

  pair(code: string): Promise<void> {
    return this.recoverSession('/auth/pair', code)
  }

  async logout(): Promise<void> {
    const session = this.session
    await this.mutate<void>('POST', '/auth/logout')
    if (this.session === session) this.session = null
  }

  async get<T>(path: ApiPath, signal?: AbortSignal): Promise<T> {
    const response = await this.fetchResponse(path, 'GET', { signal })
    return (await response.json()) as T
  }

  async mutate<T>(method: Mutation, path: ApiPath, body?: unknown, signal?: AbortSignal): Promise<T> {
    const response = await this.fetchResponse(path, method, { body, signal })
    return response.status === 204 ? undefined as T : (await response.json()) as T
  }

  taskEvents(taskId: string, cursor: string, signal: AbortSignal): Promise<Response> {
    return this.fetchResponse(`/tasks/${encodeURIComponent(taskId)}/events`, 'GET', {
      eventCursor: cursor, signal,
    })
  }
}
