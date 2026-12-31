import { isRecord, isString, request, type ApiResult } from './client'
import { parseCity, parseList, type City } from './session'

export interface RenewedBy {
  contractId: string
  contractNumber: string
  /** The confirmed start of the renewal; null while no person confirmed its terms. */
  startsOn: string | null
}

export interface Contract {
  id: string
  contractNumber: string
  /**
   * `active`, `not_started`, `expired` or `renewed` (derived on the server, OPEN-24); unknown
   * codes pass through.
   */
  status: string
  /**
   * A confirmed renewal exists, also one the caller cannot read. With `expired` it starts later:
   * the gap of docs/design/bulk-import-design.md, 5.0.
   */
  renewalConfirmed: boolean
  /** The renewing contract, started or not, only when the caller can read it too; otherwise null. */
  renewedBy: RenewedBy | null
  effectiveFrom: string | null
  effectiveTo: string | null
  /**
   * The showroom name (P-22): confirmed by an administrator, or, while it is listed in
   * `unconfirmed`, the name the file name suggests. Null when the contract has none.
   */
  showroomName: string | null
  /**
   * The values above that were read from the document or its file name and not verified by a
   * person (F-139, P-22; `unconfirmed` of ContractOut). Shown with a mark, never as confirmed data.
   */
  unconfirmed: readonly UnconfirmedField[]
  city: City
  /** Reported as true only to holders of contract:archive or contract:read_all. */
  archived: boolean
}

/** GET /api/contracts/{id}: the list fields plus the page count (ContractDetailOut). */
export interface ContractDetail extends Contract {
  pageCount: number
  /** A newer version is registered but not processed yet. Missing or not a boolean: false. */
  newerVersionPending: boolean
}

export type UnconfirmedDate = 'effective_from' | 'effective_to'
export type UnconfirmedField = UnconfirmedDate | 'showroom_name'

const UNCONFIRMED_FIELDS: readonly string[] = ['effective_from', 'effective_to', 'showroom_name']

/**
 * Strict: an array of the known names, each at most once, each naming a value that is present.
 * Anything else (missing, unknown name, duplicate, a flag on an empty value) is a malformed
 * contract, not a silently confirmed value.
 */
function parseUnconfirmed(
  value: unknown,
  present: Readonly<Record<UnconfirmedField, string | null>>,
): UnconfirmedField[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const names: UnconfirmedField[] = []
  for (const item of value as unknown[]) {
    if (!isString(item) || !UNCONFIRMED_FIELDS.includes(item) || names.includes(item as UnconfirmedField)) {
      return null
    }
    const name = item as UnconfirmedField
    if (present[name] === null) {
      return null
    }
    names.push(name)
  }
  return names
}

export interface ContractPage {
  items: Contract[]
  nextCursor: string | null
}

const PAGE_SIZE = 20

function isOptionalString(value: unknown): value is string | null {
  return value === null || isString(value)
}

/** Null: none, or one the caller cannot read. Undefined: not the documented shape. */
export function parseRenewedBy(value: unknown): RenewedBy | null | undefined {
  if (value === null) {
    return null
  }
  if (
    !isRecord(value) ||
    !isString(value['contract_id']) ||
    !isContractId(value['contract_id']) ||
    !isString(value['contract_number']) ||
    !isOptionalString(value['starts_on'])
  ) {
    return undefined
  }
  return {
    contractId: value['contract_id'],
    contractNumber: value['contract_number'],
    startsOn: value['starts_on'],
  }
}

function parseContract(value: unknown): Contract | null {
  if (
    !isRecord(value) ||
    !isString(value['id']) ||
    !isString(value['contract_number']) ||
    !isString(value['status']) ||
    !isOptionalString(value['effective_from']) ||
    !isOptionalString(value['effective_to'])
  ) {
    return null
  }
  // An API without the field (before P-22) has no showroom name; any other non-string is malformed.
  const showroomName = value['showroom_name'] ?? null
  if (!isOptionalString(showroomName)) {
    return null
  }
  const city = parseCity(value['city'])
  const unconfirmed = parseUnconfirmed(value['unconfirmed'], {
    effective_from: value['effective_from'],
    effective_to: value['effective_to'],
    showroom_name: showroomName,
  })
  if (city === null || unconfirmed === null) {
    return null
  }
  const renewedBy = parseRenewedBy(value['renewed_by'])
  const renewalConfirmed = value['renewal_confirmed']
  if (renewedBy === undefined || typeof renewalConfirmed !== 'boolean') {
    return null
  }
  return {
    id: value['id'],
    contractNumber: value['contract_number'],
    status: value['status'],
    renewalConfirmed,
    renewedBy,
    effectiveFrom: value['effective_from'],
    effectiveTo: value['effective_to'],
    showroomName,
    unconfirmed,
    city,
    archived: value['archived'] === true,
  }
}

function parseDetail(value: unknown): ContractDetail | null {
  const contract = parseContract(value)
  if (contract === null || !isRecord(value)) {
    return null
  }
  const pageCount = value['page_count']
  if (typeof pageCount !== 'number' || !Number.isInteger(pageCount) || pageCount < 0) {
    return null
  }
  return { ...contract, pageCount, newerVersionPending: value['newer_version_pending'] === true }
}

// Contract IDs are UUIDs, written the way the API returns them (8-4-4-4-12 hex digits).
const CONTRACT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i

/** True when `value` has the form of a contract ID. Says nothing about access: the server decides. */
export function isContractId(value: string): boolean {
  return CONTRACT_ID.test(value)
}

/**
 * One contract. The caller checks `isContractId` first, so nothing but a well-formed ID ever goes
 * into the address. Missing and forbidden contracts both come back as `notFound`.
 */
export function fetchContract(
  id: string,
  signal?: AbortSignal,
): Promise<ApiResult<ContractDetail>> {
  return request(`/contracts/${encodeURIComponent(id)}`, parseDetail, signal ? { signal } : {})
}

function parsePage(body: unknown): ContractPage | null {
  if (!isRecord(body) || !isOptionalString(body['next_cursor'])) {
    return null
  }
  const items = parseList(body['items'], parseContract)
  return items === null ? null : { items, nextCursor: body['next_cursor'] }
}

/** The server's limit for `q`, after trimming (P-23). */
export const CONTRACTS_Q_MAX = 80

/** The views of the list (docs/design/bulk-import-design.md, 5.1), in the order of the tabs. */
export const CONTRACT_VIEWS = ['current', 'upcoming', 'archive'] as const
export type ContractView = (typeof CONTRACT_VIEWS)[number]

export interface ContractsFilter {
  /** `active`; `not_started`; `expired` and `renewed`. Without it: every contract. */
  readonly view?: ContractView
  /** Only contracts whose end date is not known; not those confirmed as «not stated». */
  readonly endUnknown?: boolean
  /**
   * P-23: contract number or showroom name contains this text (trimmed, 1 to 80 characters).
   * The one piece of typed text the contract puts in an address (Architect, 2026-12-24); the
   * API's request log records the path without the query.
   */
  readonly q?: string
  /** P-23: the target picker of an upload (needs contract:upload). */
  readonly scope?: 'upload_target'
}

/**
 * One page of the contracts the server lets this user see. `cursor` is the opaque value the
 * server returned with the page before, valid only with the same filter.
 */
export function fetchContracts(
  cursor: string | null,
  signal?: AbortSignal,
  filter: ContractsFilter = {},
  limit: number = PAGE_SIZE,
): Promise<ApiResult<ContractPage>> {
  const query = new URLSearchParams({ limit: String(limit) })
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  if (filter.view !== undefined) {
    query.set('view', filter.view)
  }
  if (filter.endUnknown === true) {
    query.set('end_unknown', 'true')
  }
  if (filter.scope !== undefined) {
    query.set('scope', filter.scope)
  }
  if (filter.q !== undefined) {
    query.set('q', filter.q)
  }
  return request(`/contracts?${query.toString()}`, parsePage, signal ? { signal } : {})
}

/** Whether the server has a contract for this filter that the caller may read: one row is asked for. */
export async function hasContracts(
  filter: ContractsFilter,
  signal: AbortSignal,
): Promise<ApiResult<boolean>> {
  const result = await fetchContracts(null, signal, filter, 1)
  return result.kind === 'ok' ? { kind: 'ok', data: result.data.items.length > 0 } : result
}

/**
 * `awaiting_decision`: an uploaded version that waits for an administrator. `rejected`: an
 * administrator rejected it (P-23, "Deciding an upload").
 */
export type VersionState = 'current' | 'previous' | 'pending' | 'needs_attention' | 'awaiting_decision' | 'rejected'

export interface ContractVersion {
  version: number
  receivedAt: string
  /** Null until the version has been processed. */
  pageCount: number | null
  state: VersionState
}

const VERSION_STATES: readonly string[] = [
  'current',
  'previous',
  'pending',
  'needs_attention',
  'awaiting_decision',
  'rejected',
]

function parseVersion(value: unknown): ContractVersion | null {
  if (
    !isRecord(value) ||
    typeof value['version'] !== 'number' ||
    !Number.isInteger(value['version']) ||
    !isString(value['received_at']) ||
    !(value['page_count'] === null || Number.isInteger(value['page_count'])) ||
    !isString(value['state']) ||
    !VERSION_STATES.includes(value['state'])
  ) {
    return null
  }
  return {
    version: value['version'],
    receivedAt: value['received_at'],
    pageCount: value['page_count'] as number | null,
    state: value['state'] as VersionState,
  }
}

function parseVersions(body: unknown): ContractVersion[] | null {
  return isRecord(body) ? parseList(body['items'], parseVersion) : null
}

/** The document versions of one contract, newest first (contract:assign_city). */
export function fetchVersions(
  id: string,
  signal?: AbortSignal,
): Promise<ApiResult<ContractVersion[]>> {
  return request(
    `/contracts/${encodeURIComponent(id)}/versions`,
    parseVersions,
    signal ? { signal } : {},
  )
}
