// The search port: `POST /api/search`, proposed in docs/design/frontend-api-needs.md §9. The
// query travels only in the request body. Until the backend endpoint exists the only client is
// the development mock (`src/mocks/search.ts`); the real client will be one file implementing
// `SearchClient` with `request('/search', parse, { method: 'POST', body })`.

export const SEARCH_MAX_QUERY_LENGTH = 500
export const SEARCH_DEFAULT_LIMIT = 10

export interface SearchRequest {
  readonly query: string
  /** 1 to 20. */
  readonly limit?: number
}

/** A highlighted range in `snippet`, as UTF-16 offsets: `start` inclusive, `end` exclusive. */
export interface Highlight {
  readonly start: number
  readonly end: number
}

export interface SearchResult {
  readonly contractId: string
  readonly contractNumber: string
  readonly cityName: string
  readonly page: number
  readonly snippet: string
  readonly highlights: readonly Highlight[]
}

export interface SearchResponse {
  readonly results: readonly SearchResult[]
  readonly requestId: string | null
}

export type SearchOutcome =
  | { readonly kind: 'ok'; readonly data: SearchResponse }
  | { readonly kind: 'unauthorized' }
  | { readonly kind: 'limited' }
  | { readonly kind: 'error'; readonly requestId?: string }

export interface SearchClient {
  readonly search: (body: SearchRequest, signal?: AbortSignal) => Promise<SearchOutcome>
}

export async function loadSearchClient(): Promise<SearchClient | null> {
  if (!import.meta.env.DEV) {
    return null
  }
  const mock = await import('../mocks/search')
  return new mock.MockSearchClient()
}
