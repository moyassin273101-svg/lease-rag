// One place for every API call. The API is always called on the page's own origin under /api
// (ADR-0011): no host name, the session cookie travels as a same-origin credential, and nothing
// is cached. Who the user is and what they may see is decided by the server on every request;
// nothing here sends a user, role, permission, or city of its own.
import { API_BASE } from './health'

export type ApiResult<T> =
  | { kind: 'ok'; data: T }
  | { kind: 'unauthorized' }
  /** 429. `retryAfter`: whole seconds, only where the caller reads the header (a polled list). */
  | { kind: 'limited'; retryAfter?: number }
  /** 403: the server refused the action (no permission, or a change to oneself). */
  | { kind: 'forbidden' }
  | { kind: 'notFound'; requestId?: string }
  /**
   * 409: a duplicate or a conflict. The body is never shown; only a known `error.code` is kept:
   * `no_page_images` (the pages of the contract have no picture yet), which is not a stale form.
   */
  | { kind: 'conflict'; code?: ConflictCode }
  /**
   * 422: the server rejected the request body. Its details are never shown; only the `field`
   * codes of `error.details` are kept (short lowercase codes, never what was typed), so a screen
   * can put its own message beside the field. Absent when the answer names none.
   */
  | { kind: 'invalid'; fields?: readonly string[] }
  | { kind: 'error'; requestId?: string }

export type ConflictCode = 'no_page_images'

async function conflictOf(response: Response): Promise<{ kind: 'conflict'; code?: ConflictCode }> {
  try {
    const body: unknown = await response.json()
    const error = isRecord(body) ? body['error'] : undefined
    return isRecord(error) && error['code'] === 'no_page_images'
      ? { kind: 'conflict', code: 'no_page_images' }
      : { kind: 'conflict' }
  } catch {
    return { kind: 'conflict' }
  }
}

// A field code: a short lowercase name. Anything else in a 422 body is dropped unread.
const SAFE_FIELD = /^[a-z][a-z0-9_]{0,39}$/
const MAX_FIELDS = 32

async function invalidOf(response: Response): Promise<{ kind: 'invalid'; fields?: readonly string[] }> {
  try {
    const body: unknown = await response.json()
    const error = isRecord(body) ? body['error'] : undefined
    const details = isRecord(error) ? error['details'] : undefined
    if (!Array.isArray(details)) {
      return { kind: 'invalid' }
    }
    const fields = new Set<string>()
    for (const item of details.slice(0, MAX_FIELDS) as unknown[]) {
      const field = isRecord(item) ? item['field'] : undefined
      if (isString(field) && SAFE_FIELD.test(field)) {
        fields.add(field)
      }
    }
    return fields.size === 0 ? { kind: 'invalid' } : { kind: 'invalid', fields: [...fields] }
  } catch {
    return { kind: 'invalid' }
  }
}

export type Parser<T> = (body: unknown) => T | null

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Every key is there. Other keys are ignored: not read, not shown, not logged (Architect, 2026-12-31). */
export function hasKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return keys.every((key) => Object.hasOwn(value, key))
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

/**
 * Ends an answer whose body was not read. Without it the browser keeps the request open, and its
 * connection with it, long after the screen has shown its message (a 429, a 403, a 401).
 */
export function release(response: Response): void {
  if (!response.bodyUsed) {
    void response.body?.cancel().catch(() => undefined)
  }
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'PUT' | 'DELETE'
  body?: unknown
  signal?: AbortSignal
  /** Called with the headers of a successful answer and of a 429 (for `Retry-After` on a polled list). */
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
    try {
      return await answerOf(response, parse, options)
    } finally {
      release(response)
    }
  } catch {
    return { kind: 'error' }
  }
}

async function answerOf<T>(
  response: Response,
  parse: Parser<T>,
  options: RequestOptions,
): Promise<ApiResult<T>> {
  if (response.status === 401) {
    return { kind: 'unauthorized' }
  }
  if (response.status === 429) {
    options.onHeaders?.(response.headers)
    return { kind: 'limited' }
  }
  if (response.status === 403) {
    return { kind: 'forbidden' }
  }
  if (response.status === 409) {
    return await conflictOf(response)
  }
  if (response.status === 404) {
    const requestId = await requestIdOf(response)
    return requestId === undefined ? { kind: 'notFound' } : { kind: 'notFound', requestId }
  }
  if (response.status === 422) {
    return await invalidOf(response)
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
}

/**
 * A picture (page images, F-141). Same origin and cookie, `no-store`; the body is checked to be a
 * PNG by its type and kept only as a Blob in memory. Nothing is written to storage or a cache.
 */
export async function requestImage(path: string, signal?: AbortSignal): Promise<ApiResult<Blob>> {
  const init: RequestInit = {
    method: 'GET',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { Accept: 'image/png' },
  }
  if (signal !== undefined) {
    init.signal = signal
  }
  try {
    const response = await fetch(`${API_BASE}${path}`, init)
    try {
      if (response.status === 401) {
        return { kind: 'unauthorized' }
      }
      if (response.status === 429) {
        return { kind: 'limited' }
      }
      if (response.status === 403) {
        return { kind: 'forbidden' }
      }
      if (response.status === 404) {
        const requestId = await requestIdOf(response)
        return requestId === undefined ? { kind: 'notFound' } : { kind: 'notFound', requestId }
      }
      if (!response.ok || response.headers.get('Content-Type')?.split(';')[0]?.trim() !== 'image/png') {
        return errorOf(await requestIdOf(response))
      }
      return { kind: 'ok', data: await response.blob() }
    } finally {
      release(response)
    }
  } catch {
    return { kind: 'error' }
  }
}
