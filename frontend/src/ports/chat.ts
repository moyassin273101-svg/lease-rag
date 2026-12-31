// The chat port: POST /api/chat, answered as Server-Sent Events (P-17, docs/design/phase7-plan.md
// §5; docs/design/frontend-api-needs.md §5). The real client is `src/api/chat.ts`; a development
// server started with VITE_CHAT_MOCK=1 uses `src/mocks/chat.ts`, which never reaches a production
// build (src/test/bundle.test.ts).
//
// Saved conversations (P-24): section 9 of docs/design/p24-chat-archive-design.md.
import type { ApiResult } from '../api/client'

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
  /**
   * The status when the answer, or the reopened conversation, was read: it is not stored
   * (bulk-import-design.md, 6.2). Null when the server sends none; unknown codes pass through.
   */
  readonly status: string | null
  /** Null for a contract that a list, count or aggregate tool returned (no page, P-19). */
  readonly page: number | null
  /** Null in a reopened conversation: the passage is not stored with it (P-24). */
  readonly snippet: string | null
}

/** One contract of a tool result (P-19 `results` event; frontend-api-needs.md §5). */
export interface ResultRow {
  readonly ref: string
  /** The `[n]` the answer uses to cite this row. */
  readonly index: number
  readonly contractId: string
  readonly contractNumber: string
  readonly cityName: string
  readonly status: ContractStatus
  readonly startDate: string | null
  readonly endDate: string | null
  readonly annualRent: number | null
}

export type RentOp = 'min' | 'max' | 'avg' | 'sum'

/** At most this many rows come in one result; a count covers every matching contract. */
export const RESULT_MAX_ROWS = 50

/** A status code as sent: a code this build does not know is shown as unknown, not refused. */
export type ContractStatus = string

/** The filters a tool applied, as the server sent them (F-135); shown read-only, never sent. */
export interface AppliedFilters {
  /** One status or `any`; absent when a count covered several (`statuses`). */
  readonly status?: ContractStatus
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

/** What `done` says about saving (P-24). */
export type SavedState =
  | { readonly kind: 'saved'; readonly conversationId: string }
  /** Asked to save, and not stored. */
  | { readonly kind: 'notSaved' }
  /** Neither key: saving was not asked for, or a greeting that starts no conversation. */
  | { readonly kind: 'none' }

export type ChatOutcome =
  | { readonly kind: 'done'; readonly saved: SavedState }
  /** The caller stopped the request. */
  | { readonly kind: 'aborted' }
  | { readonly kind: 'unauthorized' }
  /** 403: the server refused the chat to this user. */
  | { readonly kind: 'forbidden' }
  /** 422: the question or the history was not accepted. */
  | { readonly kind: 'invalid' }
  /** 429; `retryAfterSeconds` from a valid `Retry-After` (whole seconds), else absent. */
  | { readonly kind: 'limited'; readonly retryAfterSeconds?: number }
  /** 404: the saved conversation is not the caller's or no longer exists. */
  | { readonly kind: 'conversationGone' }
  /** 409 `conversation_limit`: no room for another saved conversation. */
  | { readonly kind: 'conversationLimit' }
  /** 409 `conversation_full`: this conversation takes no more messages. */
  | { readonly kind: 'conversationFull' }
  /** 503: no chat model is configured. */
  | { readonly kind: 'unavailable' }
  /** The stream broke off (network, or an `error` event): the text so far is incomplete. */
  | { readonly kind: 'interrupted'; readonly requestId?: string }
  /** No answer, or an answer that did not parse; nothing of it is rendered. */
  | { readonly kind: 'error'; readonly requestId?: string }

/** One question as it is sent. */
export type ChatRequest =
  /** Not saved: the earlier turns travel with the question, and nothing is written. */
  | { readonly save: false; readonly turns: readonly ChatTurn[] }
  /** Saved: the new question alone; the server reads the earlier turns from the conversation. */
  | { readonly save: true; readonly question: string; readonly conversationId: string | null }

/** One row of the user's saved conversations. */
export interface ConversationSummary {
  readonly id: string
  readonly title: string
  readonly lastMessageAt: string
}

export interface ConversationsPage {
  readonly items: readonly ConversationSummary[]
  readonly nextCursor: string | null
  readonly total: number
  readonly maxConversations: number
}

export type StoredMessage =
  | { readonly role: 'user'; readonly text: string }
  /** It rests on a contract the user may no longer read: nothing of it is sent. */
  | { readonly role: 'assistant'; readonly hidden: true }
  | {
      readonly role: 'assistant'
      readonly hidden: false
      readonly text: string
      readonly createdAt: string
      /** Null for a result that did not match its shape: not rendered, a note is shown. */
      readonly results: readonly (ChatResult | null)[]
      readonly citations: readonly Citation[]
    }

export interface StoredConversation {
  readonly id: string
  readonly messages: readonly StoredMessage[]
  /** No room for another question and its answer. */
  readonly full: boolean
}

/** The user's saved conversations. Owner only: the server returns no one else's. */
export interface ConversationsPort {
  readonly list: (
    cursor: string | null,
    limit: number,
    signal?: AbortSignal,
  ) => Promise<ApiResult<ConversationsPage>>
  readonly open: (id: string, signal?: AbortSignal) => Promise<ApiResult<StoredConversation>>
  readonly remove: (id: string) => Promise<ApiResult<true>>
  readonly removeAll: () => Promise<ApiResult<true>>
}

export interface ChatPort {
  readonly conversations: ConversationsPort
  /** True for the development mock: the screen then labels the answer as sample data. */
  readonly mock: boolean
  /** Sends the question in a request body and streams the answer. Never rejects. */
  readonly streamAnswer: (
    request: ChatRequest,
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
