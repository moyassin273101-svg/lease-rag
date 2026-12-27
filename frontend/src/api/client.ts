// One place for every API call. The API is always called on the page's own origin under /api
// (ADR-0011): no host name, the session cookie travels as a same-origin credential, and nothing
// is cached. Who the user is and what they may see is decided by the server on every request;
// nothing here sends a user, role, permission, or city of its own.
import { API_BASE } from './health'

export type ApiResult<T> =
  | { kind: 'ok'; data: T }
  | { kind: 'unauthorized' }
  | { kind: 'limited' }
  /** 403: the server refused the action (no permission, or a change to oneself). */
  | { kind: 'forbidden' }
  | { kind: 'notFound'; requestId?: string }
  /** 409: a duplicate or a conflict. The body names nothing and is never shown. */
  | { kind: 'conflict' }
  /** 422: the server rejected the request body. Its details are never shown. */
  | { kind: 'invalid' }
  | { kind: 'error'; requestId?: string }

export type Parser<T> = (body: unknown) => T | null

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function isString(value: unknown): value is string {
  return typeof value === 'string'
}

// The server's request ID (X-Request-ID, also in error bodies). Only a short token is shown to the
// user, so support can find the log line; anything else in the response is never displayed.
const SAFE_REQUEST_ID = /^[A-Za-z0-9_-]{1,64}$/

export async function requestIdOf(response: Response): Promise<string | undefined> {
  const header = response.headers.get('X-Request-ID')
  if (header !== null && SAFE_REQUEST_ID.test(header)) {
    return header
  }
  try {
    const body: unknown = await response.json()
    const error = isRecord(body) ? body['error'] : undefined
    const id = isRecord(error) ? error['request_id'] : undefined
    return isString(id) && SAFE_REQUEST_ID.test(id) ? id : undefined
  } catch {
    return undefined
  }
}

function errorOf(requestId: string | undefined): { kind: 'error'; requestId?: string } {
  return requestId === undefined ? { kind: 'error' } : { kind: 'error', requestId }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT'
  body?: unknown
  signal?: AbortSignal
  /** Called with the headers of a successful answer (for `Retry-After` on a polled list). */
  onHeaders?: (headers: Headers) => void
}

/** Calls the API and checks the shape of the answer. A body that does not parse is an error. */
export async function request<T>(
  path: string,
  parse: Parser<T>,
  options: RequestOptions = {},
): Promise<ApiResult<T>> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const init: RequestInit = {
    method: options.method ?? 'GET',
    cache: 'no-store',
    credentials: 'same-origin',
    headers,
  }
  if (options.signal !== undefined) {
    init.signal = options.signal
  }
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(options.body)
  }

  try {
    const response = await fetch(`${API_BASE}${path}`, init)
    if (response.status === 401) {
      return { kind: 'unauthorized' }
    }
    if (response.status === 429) {
      return { kind: 'limited' }
    }
    if (response.status === 403) {
      return { kind: 'forbidden' }
    }
    if (response.status === 409) {
      return { kind: 'conflict' }
    }
    if (response.status === 404) {
      const requestId = await requestIdOf(response)
      return requestId === undefined ? { kind: 'notFound' } : { kind: 'notFound', requestId }
    }
    if (response.status === 422) {
      return { kind: 'invalid' }
    }
    if (!response.ok) {
      return errorOf(await requestIdOf(response))
    }
    let body: unknown = null
    if (response.status !== 204) {
      try {
        // An empty success body is `null` for the parser (a 200 with only a cookie, for example).
        const text = await response.text()
        body = text.trim() === '' ? null : JSON.parse(text)
      } catch {
        // A body that is not JSON: an error, but keep the server's request ID for support.
        return errorOf(await requestIdOf(response))
      }
    }
    const data = parse(body)
    if (data !== null) {
      options.onHeaders?.(response.headers)
    }
    return data === null ? errorOf(await requestIdOf(response)) : { kind: 'ok', data }
  } catch {
    return { kind: 'error' }
  }
}
