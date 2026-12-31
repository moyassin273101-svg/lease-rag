// The search port: `POST /api/search` (docs/design/frontend-api-needs.md §9, implemented by
// PR #17). The query travels only in the request body. Every build uses the real client
// (`src/api/search.ts`); a development server started with VITE_SEARCH_MOCK=1 uses the mock
// instead. The mock is behind `import.meta.env.DEV`, so it never reaches the production bundle.

import type { KnownStatus } from '../components/contractStatus'

export const SEARCH_MAX_QUERY_LENGTH = 500
export const SEARCH_DEFAULT_LIMIT = 10

/** The status filter of `search_passages` (docs/design/bulk-import-design.md, 6.2). */
export type SearchStatus = KnownStatus | 'any'

export interface SearchRequest {
  readonly query: string
  /** 1 to 20. */
  readonly limit?: number
  readonly status?: SearchStatus
}

/** A highlighted range in `snippet`, as UTF-16 offsets: `start` inclusive, `end` exclusive. */
export interface Highlight {
  readonly start: number
  readonly end: number
}

export interface SearchResult {
  readonly contractId: string
  readonly contractNumber: string
  /** Derived; null when the server sends none. An unknown code passes through. */
  readonly status: string | null
  readonly cityName: string
  readonly page: number
  readonly snippet: string
  readonly highlights: readonly Highlight[]
  /** A newer version of this contract is registered and not yet loaded (P-15). Not shown yet. */
  readonly newerVersionPending: boolean
}

export interface SearchResponse {
  readonly results: readonly SearchResult[]
  readonly requestId: string | null
}

export type SearchOutcome =
  | { readonly kind: 'ok'; readonly data: SearchResponse }
  | { readonly kind: 'unauthorized' }
  | { readonly kind: 'limited' }
  /** 422: the server did not accept the query. */
  | { readonly kind: 'invalid' }
  | { readonly kind: 'error'; readonly requestId?: string }

export interface SearchClient {
  /** True for the development mock: the screen then labels its results as sample data. */
  readonly mock: boolean
  readonly search: (body: SearchRequest, signal?: AbortSignal) => Promise<SearchOutcome>
}

export async function loadSearchClient(): Promise<SearchClient | null> {
  if (import.meta.env.DEV && import.meta.env.VITE_SEARCH_MOCK === '1') {
    const mock = await import('../mocks/search')
    return new mock.MockSearchClient()
  }
  const real = await import('../api/search')
  return new real.RealSearchClient()
}
