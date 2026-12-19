import { isRecord, isString, request, type ApiResult } from './client'
import { parseCity, parseList, type City } from './session'

export interface Contract {
  id: string
  contractNumber: string
  status: string
  effectiveFrom: string | null
  effectiveTo: string | null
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
  if (city === null) {
    return null
  }
  return {
    id: value['id'],
    contractNumber: value['contract_number'],
    status: value['status'],
    effectiveFrom: value['effective_from'],
    effectiveTo: value['effective_to'],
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
