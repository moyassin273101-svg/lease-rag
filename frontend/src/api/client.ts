// One place for every API call. The API is always called on the page's own origin under /api
// (ADR-0011): no host name, the session cookie travels as a same-origin credential, and nothing
// is cached. Who the user is and what they may see is decided by the server on every request;
// nothing here sends a user, role, permission, or city of its own.
import { API_BASE } from './health'

export type ApiResult<T> =
  | { kind: 'ok'; data: T }
  | { kind: 'unauthorized' }
  | { kind: 'limited' }
  | { kind: 'error' }

export type Parser<T> = (body: unknown) => T | null

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function isString(value: unknown): value is string {
  return typeof value === 'string'
}

interface RequestOptions {
  method?: 'GET' | 'POST'
  body?: unknown
  signal?: AbortSignal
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
    if (!response.ok) {
      return { kind: 'error' }
    }
    const body: unknown = response.status === 204 ? null : await response.json()
    const data = parse(body)
    return data === null ? { kind: 'error' } : { kind: 'ok', data }
  } catch {
    return { kind: 'error' }
  }
}
