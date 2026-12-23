// The real admin client (src/lease_rag/api/admin.py). Request bodies hold exactly the fields the
// API accepts: it refuses unknown fields with a 422. IDs go into the path only after a UUID check,
// so nothing typed by the user ever lands in an address.
import type {
  AdminCity,
  AdminPort,
  AdminUser,
  AttentionItem,
  CityChange,
  ConfirmPending,
  NewCity,
  Page,
  PendingContract,
  TemporaryPassword,
  UserChange,
} from '../ports/admin'
import { LOGIN_NAME } from '../ports/admin'
import { isRecord, isString, request, type ApiResult, type Parser } from './client'
import { isContractId } from './contracts'
import { parseCity, parseList, type City } from './session'

const PAGE_SIZE = 20

function isInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

function isConfidence(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value)
}

function isCursor(value: unknown): value is string | null {
  return value === null || isString(value)
}

function parseStrings(value: unknown): string[] | null {
  return parseList(value, (item) => (isString(item) ? item : null))
}

function parsePending(value: unknown): PendingContract | null {
  if (
    !isRecord(value) ||
    !isString(value['id']) ||
    !isString(value['contract_number']) ||
    !isInteger(value['page_count']) ||
    !isString(value['received_at'])
  ) {
    return null
  }
  let suggestion: PendingContract['suggestion'] = null
  const rawSuggestion = value['suggestion']
  if (rawSuggestion !== null) {
    if (
      !isRecord(rawSuggestion) ||
      !isConfidence(rawSuggestion['confidence']) ||
      !isString(rawSuggestion['method'])
    ) {
      return null
    }
    const city = parseCity(rawSuggestion['city'])
    if (city === null) {
      return null
    }
    suggestion = {
      city,
      confidence: rawSuggestion['confidence'],
      method: rawSuggestion['method'],
    }
  }
  let numberReading: PendingContract['numberReading'] = null
  const rawReading = value['number_reading']
  if (rawReading !== null) {
    if (
      !isRecord(rawReading) ||
      !isString(rawReading['value']) ||
      !isInteger(rawReading['page']) ||
      !isConfidence(rawReading['confidence'])
    ) {
      return null
    }
    numberReading = {
      value: rawReading['value'],
      page: rawReading['page'],
      confidence: rawReading['confidence'],
    }
  }
  return {
    id: value['id'],
    contractNumber: value['contract_number'],
    pageCount: value['page_count'],
    receivedAt: value['received_at'],
    suggestion,
    numberReading,
  }
}

function parseAttention(value: unknown): AttentionItem | null {
  if (
    !isRecord(value) ||
    !isString(value['contract_id']) ||
    !isString(value['contract_number']) ||
    !isInteger(value['version']) ||
    !isString(value['reason']) ||
    !isString(value['since'])
  ) {
    return null
  }
  const city = parseCity(value['city'])
  return city === null
    ? null
    : {
        contractId: value['contract_id'],
        contractNumber: value['contract_number'],
        city,
        version: value['version'],
        reason: value['reason'],
        since: value['since'],
      }
}

function pageOf<T>(parseItem: (item: unknown) => T | null): Parser<Page<T>> {
  return (body) => {
    if (!isRecord(body) || !isCursor(body['next_cursor'])) {
      return null
    }
    const items = parseList(body['items'], parseItem)
    return items === null ? null : { items, nextCursor: body['next_cursor'] }
  }
}

function itemsOf<T>(parseItem: (item: unknown) => T | null): Parser<T[]> {
  return (body) => (isRecord(body) ? parseList(body['items'], parseItem) : null)
}

export function parseAdminCity(value: unknown): AdminCity | null {
  const city = parseCity(value)
  if (
    city === null ||
    !isRecord(value) ||
    typeof value['is_system'] !== 'boolean' ||
    typeof value['is_active'] !== 'boolean'
  ) {
    return null
  }
  const variants = parseStrings(value['variants'])
  return variants === null
    ? null
    : { ...city, isSystem: value['is_system'], isActive: value['is_active'], variants }
}

export function parseAdminUser(value: unknown): AdminUser | null {
  if (
    !isRecord(value) ||
    !isString(value['id']) ||
    !isString(value['display_name']) ||
    typeof value['is_active'] !== 'boolean'
  ) {
    return null
  }
  const cities = parseList(value['cities'], parseCity)
  const roles = parseStrings(value['roles'])
  return cities === null || roles === null
    ? null
    : {
        id: value['id'],
        displayName: value['display_name'],
        isActive: value['is_active'],
        cities,
        roles,
      }
}

const done = (): true => true

function pageQuery(cursor: string | null): string {
  const query = new URLSearchParams({ limit: String(PAGE_SIZE) })
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return query.toString()
}

function withSignal(signal: AbortSignal | undefined): { signal?: AbortSignal } {
  return signal === undefined ? {} : { signal }
}

/** A malformed ID is never sent: it gets the same answer the server gives an unknown one. */
const NOT_FOUND = Promise.resolve({ kind: 'notFound' } as const)

/** Exactly `{login_name, temporary_password}`; the password is kept only by the caller's dialog. */
export function parseTemporaryPassword(body: unknown): TemporaryPassword | null {
  if (!isRecord(body)) {
    return null
  }
  const keys = Object.keys(body)
  const loginName = body['login_name']
  const temporaryPassword = body['temporary_password']
  if (
    keys.length !== 2 ||
    !isString(loginName) ||
    !LOGIN_NAME.test(loginName) ||
    !isString(temporaryPassword) ||
    temporaryPassword.length < 8 ||
    temporaryPassword.length > 256
  ) {
    return null
  }
  return { loginName, temporaryPassword }
}

export function confirmBody(body: ConfirmPending): Record<string, string> {
  const payload: Record<string, string> = {
    city_id: body.cityId,
    contract_number: body.contractNumber,
  }
  if (body.renewsContractId !== undefined) {
    payload['renews_contract_id'] = body.renewsContractId
  }
  return payload
}

export function cityChangeBody(change: CityChange): Record<string, unknown> {
  const body: Record<string, unknown> = {}
  if (change.name !== undefined) {
    body['name'] = change.name
  }
  if (change.nameAr !== undefined) {
    body['name_ar'] = change.nameAr
  }
  if (change.isActive !== undefined) {
    body['is_active'] = change.isActive
  }
  if (change.addVariants !== undefined && change.addVariants.length > 0) {
    body['add_variants'] = [...change.addVariants]
  }
  return body
}

export function userChangeBody(change: UserChange): Record<string, unknown> {
  const body: Record<string, unknown> = {}
  if (change.isActive !== undefined) {
    body['is_active'] = change.isActive
  }
  if (change.cityIds !== undefined) {
    body['city_ids'] = [...change.cityIds]
  }
  return body
}

export const realAdminPort: AdminPort = {
  mock: false,
  listPending: (cursor, signal) =>
    request(`/admin/pending?${pageQuery(cursor)}`, pageOf(parsePending), withSignal(signal)),
  confirmPending: (contractId, body): Promise<ApiResult<true>> =>
    isContractId(contractId)
      ? request(`/admin/pending/${contractId}/confirm`, done, {
          method: 'POST',
          body: confirmBody(body),
        })
      : NOT_FOUND,
  listAttention: (cursor, signal) =>
    request(
      `/admin/needs-attention?${pageQuery(cursor)}`,
      pageOf(parseAttention),
      withSignal(signal),
    ),
  listAssignableCities: (signal): Promise<ApiResult<City[]>> =>
    request('/cities', itemsOf(parseCity), withSignal(signal)),
  listAdminCities: (signal) => request('/admin/cities', itemsOf(parseAdminCity), withSignal(signal)),
  createCity: (city: NewCity) =>
    request('/admin/cities', parseAdminCity, {
      method: 'POST',
      body: { code: city.code, name: city.name, name_ar: city.nameAr },
    }),
  updateCity: (cityId, change): Promise<ApiResult<AdminCity>> =>
    isContractId(cityId)
      ? request(`/admin/cities/${cityId}`, parseAdminCity, {
          method: 'PATCH',
          body: cityChangeBody(change),
        })
      : NOT_FOUND,
  listUsers: (signal) => request('/admin/users', itemsOf(parseAdminUser), withSignal(signal)),
  updateUser: (userId, change): Promise<ApiResult<AdminUser>> =>
    isContractId(userId)
      ? request(`/admin/users/${userId}`, parseAdminUser, {
          method: 'PATCH',
          body: userChangeBody(change),
        })
      : NOT_FOUND,
  setTemporaryPassword: (userId, loginName): Promise<ApiResult<TemporaryPassword>> => {
    const name = loginName.trim().toLowerCase()
    if (!isContractId(userId)) {
      return NOT_FOUND
    }
    if (!LOGIN_NAME.test(name)) {
      return Promise.resolve({ kind: 'invalid' })
    }
    return request(`/admin/users/${userId}/password`, parseTemporaryPassword, {
      method: 'POST',
      body: { login_name: name },
    })
  },
}
