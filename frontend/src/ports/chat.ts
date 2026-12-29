// The chat port: POST /api/chat, answered as Server-Sent Events (P-17, docs/design/phase7-plan.md
// §5; docs/design/frontend-api-needs.md §5). The real client is `src/api/chat.ts`; a development
// server started with VITE_CHAT_MOCK=1 uses `src/mocks/chat.ts`, which never reaches a production
// build (src/test/bundle.test.ts).

/** The server's limits (src/lease_rag/api/chat.py); the client trims the history to fit them. */
export const CHAT_MAX_TURNS = 10
export const CHAT_MAX_TURN_CHARS = 2_000
export const CHAT_MAX_TOTAL_CHARS = 8_000
/** The server lets one user have this many answers in flight. */
export const CHAT_MAX_IN_FLIGHT = 2

/** One turn of the conversation as the API takes it: `{role, content}`. */
export interface ChatTurn {
  readonly role: 'user' | 'assistant'
  readonly content: string
}

/** A passage the answer cites. The server only cites contracts the caller may read. */
export interface Citation {
  readonly contractId: string
  readonly contractNumber: string
  readonly cityName: string
  /** Null for a contract that a list, count or aggregate tool returned (no page, P-19). */
  readonly page: number | null
  readonly snippet: string
}

/** One contract of a tool result (P-19 `results` event; frontend-api-needs.md §5). */
export interface ResultRow {
  readonly ref: string
  /** The `[n]` the answer uses to cite this row. */
  readonly index: number
  readonly contractId: string
  readonly contractNumber: string
  readonly cityName: string
  readonly status: 'active' | 'expired' | 'renewed'
  readonly startDate: string | null
  readonly endDate: string | null
  readonly annualRent: number | null
}

export type RentOp = 'min' | 'max' | 'avg' | 'sum'

/** At most this many rows come in one result; a count covers every matching contract. */
export const RESULT_MAX_ROWS = 50

/** The filters a tool applied, as the server sent them (F-135); shown read-only, never sent. */
export type ContractStatus = 'active' | 'expired' | 'renewed'

export interface AppliedFilters {
  /** One status or every one; absent when a count covered several (`statuses`). */
  readonly status?: ContractStatus | 'any'
  /** Two statuses counted together (count_contracts); never with `status`. */
  readonly statuses?: readonly ContractStatus[]
  /** Absent without a city filter; empty when the asked city matched none of the user's. */
  readonly cities?: readonly string[]
  readonly startFrom?: string
  readonly startTo?: string
  readonly endFrom?: string
  readonly endTo?: string
  readonly rentMin?: number
  readonly rentMax?: number
}

export type ChatResult = ChatResultBody & { readonly filters: AppliedFilters | null }

type ChatResultBody =
  /** A passage search limited to a city: no rows, only the applied filters. */
  | { readonly tool: 'search_passages'; readonly rows: readonly [] }
  | { readonly tool: 'list_contracts'; readonly rows: readonly ResultRow[] }
  | {
      readonly tool: 'count_contracts'
      readonly rows: readonly ResultRow[]
      readonly count: number
      /** The count per status, from the same query as `count` (they add up to it). */
      readonly byStatus?: readonly (readonly [ContractStatus, number])[]
    }
  | {
      readonly tool: 'aggregate_rent'
      readonly rows: readonly ResultRow[]
      readonly op: RentOp
      readonly value: number | null
      readonly contractsWithRent: number
    }

export interface ChatStreamHandlers {
  /** Called with each new piece of the answer, as plain text. */
  readonly onDelta: (delta: string) => void
  /** Called once, after the text, with the citations of the answer (maybe none). */
  readonly onCitations: (citations: Citation[]) => void
  /**
   * Called for each `results` event: the checked result, or null when the event did not match
   * its shape (it is then not rendered; the screen shows a neutral note).
   */
  readonly onResults: (result: ChatResult | null) => void
}

export type ChatOutcome =
  | { readonly kind: 'done' }
  /** The caller stopped the request. */
  | { readonly kind: 'aborted' }
  | { readonly kind: 'unauthorized' }
  /** 403: the server refused the chat to this user. */
  | { readonly kind: 'forbidden' }
  /** 422: the question or the history was not accepted. */
  | { readonly kind: 'invalid' }
  /** 429; `retryAfterSeconds` from a valid `Retry-After` (whole seconds), else absent. */
  | { readonly kind: 'limited'; readonly retryAfterSeconds?: number }
  /** 503: no chat model is configured. */
  | { readonly kind: 'unavailable' }
  /** The stream broke off (network, or an `error` event): the text so far is incomplete. */
  | { readonly kind: 'interrupted'; readonly requestId?: string }
  /** No answer, or an answer that did not parse; nothing of it is rendered. */
  | { readonly kind: 'error'; readonly requestId?: string }

export interface ChatPort {
  /** True for the development mock: the screen then labels the answer as sample data. */
  readonly mock: boolean
  /** Sends the turns in a request body and streams the answer. Never rejects. */
  readonly streamAnswer: (
    turns: readonly ChatTurn[],
    handlers: ChatStreamHandlers,
    signal: AbortSignal,
  ) => Promise<ChatOutcome>
}

/**
 * The turns sent for a new question: at most CHAT_MAX_TURNS, each at most CHAT_MAX_TURN_CHARS,
 * together at most CHAT_MAX_TOTAL_CHARS. The oldest turns go first; the last turn (the question)
 * is always kept. Empty turns are left out (the server rejects them).
 */
export function trimHistory(history: readonly ChatTurn[], question: string): ChatTurn[] {
  const last: ChatTurn = { role: 'user', content: question.trim().slice(0, CHAT_MAX_TURN_CHARS) }
  const earlier = history
    .map((turn) => ({ role: turn.role, content: turn.content.trim().slice(0, CHAT_MAX_TURN_CHARS) }))
    .filter((turn) => turn.content !== '')
    .slice(-(CHAT_MAX_TURNS - 1))
  let total = last.content.length + earlier.reduce((sum, turn) => sum + turn.content.length, 0)
  while (earlier.length > 0 && total > CHAT_MAX_TOTAL_CHARS) {
    const dropped = earlier.shift()
    total -= dropped?.content.length ?? 0
  }
  return [...earlier, last]
}

export async function loadChatPort(): Promise<ChatPort> {
  if (import.meta.env.DEV && import.meta.env.VITE_CHAT_MOCK === '1') {
    const mock = await import('../mocks/chat')
    return mock.mockChatPort
  }
  const real = await import('../api/chat')
  return real.realChatPort
}
