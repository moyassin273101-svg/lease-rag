import { isRecord, isString, request, type ApiResult } from './client'

export interface City {
  id: string
  code: string
  name: string
  nameAr: string
}

export interface Me {
  displayName: string
  cities: City[]
  /** Permission codes. Shown so the UI can hide what the user cannot do; the server decides. */
  permissions: string[]
}

export interface DevUser {
  username: string
  displayName: string
}

export function parseCity(value: unknown): City | null {
  if (
    !isRecord(value) ||
    !isString(value['id']) ||
    !isString(value['code']) ||
    !isString(value['name']) ||
    !isString(value['name_ar'])
  ) {
    return null
  }
  return { id: value['id'], code: value['code'], name: value['name'], nameAr: value['name_ar'] }
}

export function parseList<T>(value: unknown, parseItem: (item: unknown) => T | null): T[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const items: T[] = []
  for (const raw of value as unknown[]) {
    const item = parseItem(raw)
    if (item === null) {
      return null
    }
    items.push(item)
  }
  return items
}

function parseStringList(value: unknown): string[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const items: string[] = []
  for (const raw of value as unknown[]) {
    if (!isString(raw)) {
      return null
    }
    items.push(raw)
  }
  return items
}

function parseMe(body: unknown): Me | null {
  if (!isRecord(body) || !isString(body['display_name'])) {
    return null
  }
  const cities = parseList(body['cities'], parseCity)
  const permissions = parseStringList(body['permissions'])
  return cities === null || permissions === null
    ? null
    : { displayName: body['display_name'], cities, permissions }
}

function parseDevUser(value: unknown): DevUser | null {
  if (!isRecord(value) || !isString(value['username']) || !isString(value['display_name'])) {
    return null
  }
  return { username: value['username'], displayName: value['display_name'] }
}

function parseDevUsers(body: unknown): DevUser[] | null {
  return isRecord(body) ? parseList(body['users'], parseDevUser) : null
}

const done = (): true => true

/** The signed-in user, as the server sees them now. */
export function fetchMe(signal: AbortSignal): Promise<ApiResult<Me>> {
  return request('/me', parseMe, { signal })
}

/** The development users. Exists only where the development login is switched on. */
export function fetchDevUsers(signal: AbortSignal): Promise<ApiResult<DevUser[]>> {
  return request('/auth/dev-users', parseDevUsers, { signal })
}

/** Development login. The user name goes in the request body, never in the address. */
export function devLogin(username: string): Promise<ApiResult<true>> {
  return request('/auth/dev-login', done, { method: 'POST', body: { username } })
}

/**
 * Password login (P-22F). Assumed contract, until the backend PR that adds it is merged (F-128):
 * `POST /api/auth/login` with `{username, password}` in the JSON body; 204 (or 200) and the
 * session cookie on success; one 401 for an unknown user and a wrong password alike; 429 when
 * limited. The password is never kept by the frontend beyond the form field.
 */
export interface LoginOutcome {
  /** True when the server asks for a new password before anything else (#37). */
  readonly mustChangePassword: boolean
}

/** No body (204, or 200 with an empty body), or `{must_change_password: boolean}`. */
export function parseLoginOutcome(body: unknown): LoginOutcome | null {
  if (body === null) {
    return { mustChangePassword: false }
  }
  if (!isRecord(body)) {
    return null
  }
  const flag = body['must_change_password']
  if (flag === undefined) {
    return { mustChangePassword: false }
  }
  return typeof flag === 'boolean' ? { mustChangePassword: flag } : null
}

export function passwordLogin(username: string, password: string): Promise<ApiResult<LoginOutcome>> {
  return request('/auth/login', parseLoginOutcome, { method: 'POST', body: { username, password } })
}

export function logout(): Promise<ApiResult<true>> {
  return request('/auth/logout', done, { method: 'POST' })
}
