// GET /api/admin/contracts: the full contracts table (P-23, permission contract:read_details;
// "Contracts access and upload (P-23)" in docs/design/frontend-api-needs.md). The rows are what the
// server returns under the caller's access; nothing here widens or narrows them. Every value is
// checked: a row that breaks the documented shape makes the whole answer an error.
import { isRecord, isString, request, type ApiResult } from './client'
import { isContractId, type ContractView, type RenewedBy, type UnconfirmedField } from './contracts'
import { parseCity, parseList, type City } from './session'
import type { KnownStatus } from '../components/contractStatus'

export type Confirmation = 'pending' | 'terms_unconfirmed' | 'needs_review' | 'confirmed'

export const CONFIRMATIONS: readonly Confirmation[] = [
  'pending',
  'terms_unconfirmed',
  'needs_review',
  'confirmed',
]

export type SortKey = 'contract_number' | 'effective_to' | 'annual_rent' | 'created_at'

export const SORT_KEYS: readonly SortKey[] = [
  'contract_number',
  'effective_to',
  'annual_rent',
  'created_at',
]

export interface Confirmer {
  readonly id: string
  readonly displayName: string
}

export interface AdminContract {
  readonly id: string
  /** Provisional (`DOC-…`) while `confirmation` is `pending`. */
  readonly contractNumber: string
  readonly showroomName: string | null
  readonly unconfirmed: readonly UnconfirmedField[]
  /** Null while the contract waits for its city. */
  readonly city: City | null
  /** Derived; a code this build does not know passes through and is shown as unknown. */
  readonly status: string
  readonly renewedBy: RenewedBy | null
  readonly effectiveFrom: string | null
  readonly effectiveTo: string | null
  readonly startHijri: string | null
  readonly endHijri: string | null
  /** Confirmed value only; null until the terms are confirmed. */
  readonly annualRent: number | null
  readonly endNotStated: boolean
  readonly rentNotStated: boolean
  /** As read from the current version. No person confirmed them. */
  readonly lesseeName: string | null
  readonly unitNumber: string | null
  readonly confirmation: Confirmation
  readonly numberConfirmedAt: string | null
  readonly termsConfirmedAt: string | null
  readonly numberConfirmedBy: Confirmer | null
  readonly termsConfirmedBy: Confirmer | null
  /** The current document version; 0 while none is processed. */
  readonly version: number
  readonly versionCount: number
  readonly newerVersionPending: boolean
  readonly pageCount: number
  readonly archived: boolean
  readonly createdAt: string
}

export interface AdminContractsPage {
  readonly items: readonly AdminContract[]
  readonly nextCursor: string | null
  /** The contracts that match the filters and that the caller can read, on every page. */
  readonly total: number
}

/** The filters and the order of one listing. A cursor is valid only with the same ones. */
export interface AdminContractsQuery {
  /** The open tab, as on the readers' list. */
  readonly view: ContractView
  /** Trimmed text, 1 to 80 characters, or null. */
  readonly q: string | null
  readonly cityId: string | null
  readonly status: KnownStatus | null
  readonly confirmation: Confirmation | null
  readonly sort: SortKey
  readonly descending: boolean
}

export const DEFAULT_QUERY: AdminContractsQuery = {
  view: 'current',
  q: null,
  cityId: null,
  status: null,
  confirmation: null,
  sort: 'contract_number',
  descending: false,
}

/** The server's limit for `q`, after trimming. */
export const Q_MAX = 80

const PAGE_SIZE = 20

function isText(value: unknown): value is string | null {
  return value === null || isString(value)
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function parseConfirmer(value: unknown): Confirmer | null | undefined {
  if (value === null) {
    return null
  }
  if (!isRecord(value) || !isString(value['id']) || !isString(value['display_name'])) {
    return undefined
  }
  return { id: value['id'], displayName: value['display_name'] }
}

function parseRenewedBy(value: unknown): RenewedBy | null | undefined {
  if (value === null) {
    return null
  }
  if (
    !isRecord(value) ||
    !isString(value['contract_id']) ||
    !isContractId(value['contract_id']) ||
    !isString(value['contract_number'])
  ) {
    return undefined
  }
  return { contractId: value['contract_id'], contractNumber: value['contract_number'] }
}

const UNCONFIRMED: readonly string[] = ['effective_from', 'effective_to', 'showroom_name']

/** The known names, each at most once, each naming a value that is present. */
function parseUnconfirmed(
  value: unknown,
  present: Readonly<Record<UnconfirmedField, string | null>>,
): UnconfirmedField[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const names: UnconfirmedField[] = []
  for (const item of value as unknown[]) {
    if (!isString(item) || !UNCONFIRMED.includes(item)) {
      return null
    }
    const name = item as UnconfirmedField
    if (names.includes(name) || present[name] === null) {
      return null
    }
    names.push(name)
  }
  return names
}

export function parseAdminContract(value: unknown): AdminContract | null {
  if (!isRecord(value)) {
    return null
  }
  const id = value['id']
  const status = value['status']
  const confirmation = value['confirmation']
  const annualRent = value['annual_rent']
  const effectiveFrom = value['effective_from']
  const effectiveTo = value['effective_to']
  const showroomName = value['showroom_name']
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(value['contract_number']) ||
    !isText(showroomName) ||
    !isString(status) ||
    !isString(confirmation) ||
    !(CONFIRMATIONS as readonly string[]).includes(confirmation) ||
    !isText(effectiveFrom) ||
    !isText(effectiveTo) ||
    !isText(value['start_hijri']) ||
    !isText(value['end_hijri']) ||
    !(annualRent === null || (typeof annualRent === 'number' && Number.isFinite(annualRent) && annualRent >= 0)) ||
    typeof value['end_not_stated'] !== 'boolean' ||
    typeof value['rent_not_stated'] !== 'boolean' ||
    !isText(value['lessee_name']) ||
    !isText(value['unit_number']) ||
    !isText(value['number_confirmed_at']) ||
    !isText(value['terms_confirmed_at']) ||
    !isCount(value['version']) ||
    !isCount(value['version_count']) ||
    typeof value['newer_version_pending'] !== 'boolean' ||
    !isCount(value['page_count']) ||
    typeof value['archived'] !== 'boolean' ||
    !isString(value['created_at'])
  ) {
    return null
  }
  const city = value['city'] === null ? null : parseCity(value['city'])
  const renewedBy = parseRenewedBy(value['renewed_by'])
  const numberConfirmedBy = parseConfirmer(value['number_confirmed_by'])
  const termsConfirmedBy = parseConfirmer(value['terms_confirmed_by'])
  const unconfirmed = parseUnconfirmed(value['unconfirmed'], {
    effective_from: effectiveFrom,
    effective_to: effectiveTo,
    showroom_name: showroomName,
  })
  if (
    (value['city'] !== null && city === null) ||
    renewedBy === undefined ||
    numberConfirmedBy === undefined ||
    termsConfirmedBy === undefined ||
    unconfirmed === null
  ) {
    return null
  }
  return {
    id,
    contractNumber: value['contract_number'],
    showroomName,
    unconfirmed,
    city,
    status,
    renewedBy,
    effectiveFrom,
    effectiveTo,
    startHijri: value['start_hijri'],
    endHijri: value['end_hijri'],
    annualRent,
    endNotStated: value['end_not_stated'],
    rentNotStated: value['rent_not_stated'],
    lesseeName: value['lessee_name'],
    unitNumber: value['unit_number'],
    confirmation: confirmation as Confirmation,
    numberConfirmedAt: value['number_confirmed_at'],
    termsConfirmedAt: value['terms_confirmed_at'],
    numberConfirmedBy,
    termsConfirmedBy,
    version: value['version'],
    versionCount: value['version_count'],
    newerVersionPending: value['newer_version_pending'],
    pageCount: value['page_count'],
    archived: value['archived'],
    createdAt: value['created_at'],
  }
}

export function parseAdminContractsPage(body: unknown): AdminContractsPage | null {
  if (!isRecord(body) || !isText(body['next_cursor']) || !isCount(body['total'])) {
    return null
  }
  const items = parseList(body['items'], parseAdminContract)
  return items === null ? null : { items, nextCursor: body['next_cursor'], total: body['total'] }
}

/**
 * The query string of one page. Only the filters that are set are sent, and the default sort is
 * left out. `q` is the one piece of typed text the contract puts in an address (decided by the
 * Architect, 2026-12-24): the API's request log records the path without the query.
 */
export function adminContractsQuery(
  query: AdminContractsQuery,
  cursor: string | null,
  limit: number = PAGE_SIZE,
): string {
  const params = new URLSearchParams({ limit: String(limit) })
  if (cursor !== null) {
    params.set('cursor', cursor)
  }
  params.set('view', query.view)
  if (query.cityId !== null) {
    params.set('city_id', query.cityId)
  }
  if (query.status !== null) {
    params.set('status', query.status)
  }
  if (query.confirmation !== null) {
    params.set('confirmation', query.confirmation)
  }
  if (query.q !== null) {
    params.set('q', query.q)
  }
  if (query.sort !== DEFAULT_QUERY.sort || query.descending) {
    params.set('sort', `${query.descending ? '-' : ''}${query.sort}`)
  }
  return params.toString()
}

export function fetchAdminContracts(
  query: AdminContractsQuery,
  cursor: string | null,
  signal?: AbortSignal,
  limit?: number,
): Promise<ApiResult<AdminContractsPage>> {
  // A city ID that is not a UUID is never sent: the server would answer 422, and the value can
  // only come from the list of cities it returned.
  if (query.cityId !== null && !isContractId(query.cityId)) {
    return Promise.resolve({ kind: 'invalid' })
  }
  return request(
    `/admin/contracts?${adminContractsQuery(query, cursor, limit)}`,
    parseAdminContractsPage,
    signal === undefined ? {} : { signal },
  )
}

/** Whether the table has a row for these filters: one row is asked for. */
export async function hasAdminContracts(
  query: AdminContractsQuery,
  signal: AbortSignal,
): Promise<ApiResult<boolean>> {
  const result = await fetchAdminContracts(query, null, signal, 1)
  return result.kind === 'ok' ? { kind: 'ok', data: result.data.total > 0 } : result
}
