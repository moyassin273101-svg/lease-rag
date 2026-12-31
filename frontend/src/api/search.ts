// The real search client: POST /api/search (docs/design/frontend-api-needs.md §9, PR #17). The
// query travels only in the JSON body, same origin, with the session cookie like every other call.
// The answer is checked field by field: a missing or mistyped field makes the whole answer an
// error and an unknown one is ignored, so nothing unexpected is ever rendered.
import type {
  Highlight,
  SearchClient,
  SearchOutcome,
  SearchRequest,
  SearchResponse,
  SearchResult,
} from '../ports/search'
import { hasKeys, isRecord, isString, request } from './client'
import { isContractId } from './contracts'

const SAFE_REQUEST_ID = /^[A-Za-z0-9_-]{1,64}$/

// Any integer is accepted here: a range outside the snippet (negative, inverted, too long) is
// dropped or clamped by splitHighlights, so one bad range never hides a whole valid answer.
function isOffset(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value)
}

function parseHighlight(value: unknown): Highlight | null {
  if (!isRecord(value) || !hasKeys(value, ['start', 'end'])) {
    return null
  }
  const { start, end } = value
  return isOffset(start) && isOffset(end) ? { start, end } : null
}

const RESULT_KEYS = [
  'contract_id',
  'contract_number',
  'city_name',
  'page',
  'snippet',
  'highlights',
  'status',
]
function parseResult(value: unknown): SearchResult | null {
  if (!isRecord(value) || !hasKeys(value, RESULT_KEYS)) {
    return null
  }
  const id = value['contract_id']
  const number = value['contract_number']
  const city = value['city_name']
  const page = value['page']
  const snippet = value['snippet']
  const rawHighlights = value['highlights']
  const status = value['status']
  // A notice, not data: missing or not a boolean, the result is shown without it (F-113).
  const pending = value['newer_version_pending'] === true
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(number) ||
    !isString(city) ||
    typeof page !== 'number' ||
    !Number.isInteger(page) ||
    page < 1 ||
    !isString(snippet) ||
    !isString(status) ||
    !Array.isArray(rawHighlights)
  ) {
    return null
  }
  const highlights: Highlight[] = []
  for (const raw of rawHighlights) {
    const highlight = parseHighlight(raw)
    if (highlight === null) {
      return null
    }
    highlights.push(highlight)
  }
  return {
    contractId: id,
    contractNumber: number,
    status,
    cityName: city,
    page,
    snippet,
    highlights,
    newerVersionPending: pending,
  }
}

export function parseSearchResponse(body: unknown): SearchResponse | null {
  if (!isRecord(body) || !hasKeys(body, ['results', 'request_id'])) {
    return null
  }
  const rawResults = body['results']
  const requestId = body['request_id']
  if (!Array.isArray(rawResults) || !isString(requestId)) {
    return null
  }
  const results: SearchResult[] = []
  for (const raw of rawResults) {
    const result = parseResult(raw)
    if (result === null) {
      return null
    }
    results.push(result)
  }
  return {
    results,
    requestId: SAFE_REQUEST_ID.test(requestId) ? requestId : null,
  }
}

export class RealSearchClient implements SearchClient {
  readonly mock = false

  async search(body: SearchRequest, signal?: AbortSignal): Promise<SearchOutcome> {
    const payload: { query: string; limit?: number; status?: string } = { query: body.query }
    if (body.limit !== undefined) {
      payload.limit = body.limit
    }
    if (body.status !== undefined) {
      payload.status = body.status
    }
    const options =
      signal === undefined
        ? { method: 'POST' as const, body: payload }
        : { method: 'POST' as const, body: payload, signal }
    const result = await request('/search', parseSearchResponse, options)
    switch (result.kind) {
      case 'ok':
        return { kind: 'ok', data: result.data }
      case 'unauthorized':
        return { kind: 'unauthorized' }
      case 'limited':
        return { kind: 'limited' }
      case 'invalid':
        return { kind: 'invalid' }
      // No route (a stack without PR #17) or an unexpected 404: a generic error that keeps the
      // server's request ID for support.
      case 'forbidden':
      case 'conflict':
        return { kind: 'error' }
      case 'notFound':
      case 'error':
        return result.requestId === undefined
          ? { kind: 'error' }
          : { kind: 'error', requestId: result.requestId }
    }
  }
}
