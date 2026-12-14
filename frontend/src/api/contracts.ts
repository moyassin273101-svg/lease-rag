import { isRecord, isString, request, type ApiResult } from './client'
import { parseCity, parseList, type City } from './session'

export interface Contract {
  id: string
  contractNumber: string
  status: string
  effectiveFrom: string | null
  effectiveTo: string | null
  city: City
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
  }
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
