import { isRecord, isString, request, type ApiResult } from './client'
import { parseCity, parseList, type City } from './session'

export interface RenewedBy {
  contractId: string
  contractNumber: string
}

export interface Contract {
  id: string
  contractNumber: string
  /** `active`, `expired` or `renewed` (derived on the server, OPEN-24); unknown codes pass through. */
  status: string
  /** The renewing contract, only when the caller can read it too; otherwise null. */
  renewedBy: RenewedBy | null
  effectiveFrom: string | null
  effectiveTo: string | null
  /**
   * The dates above that were read from the document by extraction and not verified by a person
   * (F-139, `unconfirmed` of ContractOut). Shown with a mark, never as confirmed data.
   */
  unconfirmed: readonly UnconfirmedDate[]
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

const UNCONFIRMED_DATES: readonly string[] = ['effective_from', 'effective_to']

/**
 * Strict: an array of the known date names, each at most once, each naming a date that is
 * present. Anything else (missing, unknown name, duplicate, a flag on an empty date) is a
 * malformed contract, not a silently confirmed date.
 */
function parseUnconfirmed(value: unknown, from: string | null, to: string | null): UnconfirmedDate[] | null {
  if (!Array.isArray(value)) {
    return null
  }
  const names: UnconfirmedDate[] = []
  for (const item of value as unknown[]) {
    if (!isString(item) || !UNCONFIRMED_DATES.includes(item) || names.includes(item as UnconfirmedDate)) {
      return null
    }
    const name = item as UnconfirmedDate
    if ((name === 'effective_from' ? from : to) === null) {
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
  const city = parseCity(value['city'])
  const unconfirmed = parseUnconfirmed(value['unconfirmed'], value['effective_from'], value['effective_to'])
  if (city === null || unconfirmed === null) {
    return null
  }
  // A missing or malformed renewed_by shows no link: the safe reading of "cannot be named".
  const rawRenewed = value['renewed_by']
  const renewedBy =
    isRecord(rawRenewed) &&
    isString(rawRenewed['contract_id']) &&
    isContractId(rawRenewed['contract_id']) &&
    isString(rawRenewed['contract_number'])
      ? { contractId: rawRenewed['contract_id'], contractNumber: rawRenewed['contract_number'] }
      : null
  return {
    id: value['id'],
    contractNumber: value['contract_number'],
    status: value['status'],
    renewedBy,
    effectiveFrom: value['effective_from'],
    effectiveTo: value['effective_to'],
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

/**
 * One page of the contracts the server lets this user see. `cursor` is the opaque value the
 * server returned with the page before; nothing typed by the user goes into the address.
 */
export function fetchContracts(
  cursor: string | null,
  signal?: AbortSignal,
): Promise<ApiResult<ContractPage>> {
  const query = new URLSearchParams({ limit: String(PAGE_SIZE) })
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return request(`/contracts?${query.toString()}`, parsePage, signal ? { signal } : {})
}

export type VersionState = 'current' | 'previous' | 'pending' | 'needs_attention'

export interface ContractVersion {
  version: number
  receivedAt: string
  /** Null until the version has been processed. */
  pageCount: number | null
  state: VersionState
}

const VERSION_STATES: readonly string[] = ['current', 'previous', 'pending', 'needs_attention']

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
