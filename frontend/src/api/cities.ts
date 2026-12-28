import { isRecord, request, type ApiResult } from './client'
import { parseCity, parseList, type City } from './session'

/**
 * GET /api/cities: the active cities without the reserved one. Readable with
 * `contract:assign_city` or `user:manage_cities`; anyone else gets a 403 and must not call it.
 */
export function fetchActiveCities(signal?: AbortSignal): Promise<ApiResult<City[]>> {
  return request(
    '/cities',
    (body) => (isRecord(body) ? parseList(body['items'], parseCity) : null),
    signal === undefined ? {} : { signal },
  )
}
