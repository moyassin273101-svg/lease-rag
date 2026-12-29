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
  ContractTerms,
  NewCity,
  Page,
  PendingContract,
  Showroom,
  TemporaryPassword,
  Terms,
  TermsField,
  TermsQueueItem,
  TermsReading,
  UserChange,
} from '../ports/admin'
import { LOGIN_NAME, TERMS_FIELDS } from '../ports/admin'
import { isRecord, isString, request, requestImage, type ApiResult, type Parser } from './client'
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
  // Absent on an API from before P-23; any other non-boolean is malformed.
  const canUpload = value['can_upload'] ?? null
  return cities === null || roles === null || !(canUpload === null || typeof canUpload === 'boolean')
    ? null
    : {
        id: value['id'],
        displayName: value['display_name'],
        isActive: value['is_active'],
        cities,
        roles,
        canUpload,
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

export function confirmBody(body: ConfirmPending): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    city_id: body.cityId,
    contract_number: body.contractNumber,
  }
  if (body.renewsContractId !== undefined) {
    payload['renews_contract_id'] = body.renewsContractId
  }
  if (body.terms !== undefined) {
    // Together or not at all: one without the other is a 422 (P-21).
    payload['terms'] = termsBody(body.terms.terms)
    payload['terms_version'] = body.terms.version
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
  if (change.canUpload !== undefined) {
    body['can_upload'] = change.canUpload
  }
  return body
}

// --- Contract terms (P-21). Strict: a value that breaks the documented rules is a malformed
// answer, never a silently empty or confirmed value.

const ISO_DAY = /^(\d{4})-(\d{2})-(\d{2})$/

/** A real Gregorian calendar day written `YYYY-MM-DD`. */
export function isIsoDate(value: unknown): value is string {
  if (!isString(value)) {
    return false
  }
  const match = ISO_DAY.exec(value)
  if (match === null) {
    return false
  }
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  const date = new Date(Date.UTC(year, month - 1, day))
  return date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
}

/** A Hijri day written `YYYY-MM-DD`: year 1300 to 1599, month 1 to 12, day 1 to 30 (the server's rule). */
export function isHijriDate(value: unknown): value is string {
  if (!isString(value)) {
    return false
  }
  const match = ISO_DAY.exec(value)
  if (match === null) {
    return false
  }
  const [year, month, day] = [Number(match[1]), Number(match[2]), Number(match[3])]
  return year >= 1300 && year <= 1599 && month >= 1 && month <= 12 && day >= 1 && day <= 30
}

/** 0 or more, at most two decimals. */
export function isRent(value: unknown): value is number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) {
    return false
  }
  const cents = value * 100
  return Math.abs(cents - Math.round(cents)) < 1e-6
}

function isOptional<T>(value: unknown, check: (item: unknown) => item is T): value is T | null {
  return value === null || check(value)
}

export function parseTerms(value: unknown): Terms | null {
  if (!isRecord(value)) {
    return null
  }
  const endNotStated = value['end_not_stated']
  const rentNotStated = value['rent_not_stated']
  const endDate = value['end_date']
  const annualRent = value['annual_rent']
  const startHijri = value['start_hijri']
  const endHijri = value['end_hijri']
  if (
    !isIsoDate(value['start_date']) ||
    typeof endNotStated !== 'boolean' ||
    typeof rentNotStated !== 'boolean' ||
    !isOptional(endDate, isIsoDate) ||
    !isOptional(annualRent, isRent) ||
    !isOptional(startHijri, isHijriDate) ||
    !isOptional(endHijri, isHijriDate) ||
    // null only with its mark, a value only without it
    (endDate === null) !== endNotStated ||
    (annualRent === null) !== rentNotStated
  ) {
    return null
  }
  return {
    startDate: value['start_date'],
    endDate,
    annualRent,
    startHijri,
    endHijri,
    endNotStated,
    rentNotStated,
  }
}

function parseReading(value: unknown): TermsReading | null | undefined {
  if (value === null) {
    return null
  }
  if (
    !isRecord(value) ||
    !isString(value['value']) ||
    !isInteger(value['page']) ||
    value['page'] < 1 ||
    !isConfidence(value['confidence'])
  ) {
    return undefined
  }
  return { value: value['value'], page: value['page'], confidence: value['confidence'] }
}

/** The five readings, every key present, each `{value, page, confidence}` or `null`. */
export function parseReadings(raw: unknown): Record<TermsField, TermsReading | null> | null {
  if (!isRecord(raw)) {
    return null
  }
  const readings: Partial<Record<TermsField, TermsReading | null>> = {}
  for (const field of TERMS_FIELDS) {
    if (!(field in raw)) {
      return null
    }
    const reading = parseReading(raw[field])
    if (reading === undefined) {
      return null
    }
    readings[field] = reading
  }
  return readings as Record<TermsField, TermsReading | null>
}

export function parseContractTerms(body: unknown): ContractTerms | null {
  if (
    !isRecord(body) ||
    !isString(body['contract_number']) ||
    typeof body['needs_review'] !== 'boolean' ||
    !isOptional(body['confirmed_at'], isString) ||
    !isRecord(body['readings']) ||
    !isString(body['version']) ||
    body['version'].length !== 32
  ) {
    return null
  }
  const readings = parseReadings(body['readings'])
  if (readings === null) {
    return null
  }
  let confirmed: Terms | null = null
  if (body['confirmed'] !== null) {
    confirmed = parseTerms(body['confirmed'])
    if (confirmed === null) {
      return null
    }
  }
  let showroom: Showroom | null = null
  if ('showroom' in body) {
    const raw = body['showroom']
    if (!isRecord(raw) || !isOptional(raw['name'], isString) || !isOptional(raw['suggested'], isString)) {
      return null
    }
    showroom = { name: raw['name'], suggested: raw['suggested'] }
  }
  return {
    contractNumber: body['contract_number'],
    showroom,
    confirmed,
    confirmedAt: body['confirmed_at'],
    needsReview: body['needs_review'],
    readings,
    version: body['version'],
  }
}

function parseTermsQueueItem(value: unknown): TermsQueueItem | null {
  if (
    !isRecord(value) ||
    !isString(value['id']) ||
    !isString(value['contract_number']) ||
    (value['state'] !== 'unconfirmed' && value['state'] !== 'needs_review')
  ) {
    return null
  }
  const city = parseCity(value['city'])
  return city === null
    ? null
    : { id: value['id'], contractNumber: value['contract_number'], city, state: value['state'] }
}

/** Exactly the documented terms object (snake_case). */
export function termsBody(terms: Terms): Record<string, unknown> {
  return {
    start_date: terms.startDate,
    end_date: terms.endDate,
    annual_rent: terms.annualRent,
    start_hijri: terms.startHijri,
    end_hijri: terms.endHijri,
    end_not_stated: terms.endNotStated,
    rent_not_stated: terms.rentNotStated,
    ...(terms.showroomName === undefined ? {} : { showroom_name: terms.showroomName }),
  }
}

/** `{terms, reason, version}`; `reason` only when given, `version` always and unchanged. */
export function saveTermsBody(terms: Terms, reason: string | null, version: string): Record<string, unknown> {
  const body: Record<string, unknown> = { terms: termsBody(terms), version }
  if (reason !== null) {
    body['reason'] = reason
  }
  return body
}

export const realAdminPort: AdminPort = {
  mock: false,
  getPageImage: (contractId, page, signal): Promise<ApiResult<Blob>> =>
    isContractId(contractId) && Number.isInteger(page) && page >= 1
      ? requestImage(`/contracts/${contractId}/pages/${String(page)}/image`, signal)
      : NOT_FOUND,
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
  listTerms: (cursor, signal) =>
    request(`/admin/terms?${pageQuery(cursor)}`, pageOf(parseTermsQueueItem), withSignal(signal)),
  getTerms: (contractId, signal): Promise<ApiResult<ContractTerms>> =>
    isContractId(contractId)
      ? request(`/admin/contracts/${contractId}/terms`, parseContractTerms, withSignal(signal))
      : NOT_FOUND,
  saveTerms: (contractId, terms, reason, version): Promise<ApiResult<true>> =>
    isContractId(contractId)
      ? request(`/admin/contracts/${contractId}/terms`, done, {
          method: 'PUT',
          body: saveTermsBody(terms, reason, version),
        })
      : NOT_FOUND,
}
