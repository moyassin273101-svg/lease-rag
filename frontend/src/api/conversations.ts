// Saved conversations (P-24): GET and DELETE under /api/chat/conversations. The contract is
// section 9 of docs/design/p24-chat-archive-design.md. The server returns the caller's own
// conversations only and decides, on every read, which answers may still be shown. Nothing here
// is kept outside the page's memory. The only part of a conversation in an address is its ID.
import type {
  ChatResult,
  Citation,
  ConversationsPage,
  ConversationsPort,
  ConversationSummary,
  StoredConversation,
  StoredMessage,
} from '../ports/chat'
import { isRecord, isString, request, type ApiResult } from './client'
import { isContractId } from './contracts'
import { parseList } from './session'

const PATH = '/chat/conversations'

/** The server's bounds for one page of the list. */
export const CONVERSATIONS_PAGE = 20
export const CONVERSATIONS_PAGE_MAX = 50

type ParseResult = (data: unknown) => ChatResult | null

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function isTimestamp(value: unknown): value is string {
  return isString(value) && /^\d{4}-\d{2}-\d{2}T/.test(value) && !Number.isNaN(Date.parse(value))
}

function parseSummary(value: unknown): ConversationSummary | null {
  if (!isRecord(value)) {
    return null
  }
  const id = value['id']
  const title = value['title']
  const last = value['last_message_at']
  if (!isString(id) || !isContractId(id) || !isString(title) || !isTimestamp(last)) {
    return null
  }
  return { id, title, lastMessageAt: last }
}

export function parseConversations(body: unknown): ConversationsPage | null {
  if (!isRecord(body)) {
    return null
  }
  const items = parseList(body['items'], parseSummary)
  const cursor = body['next_cursor']
  const total = body['total']
  const max = body['max_conversations']
  if (items === null || !(cursor === null || isString(cursor)) || !isCount(total) || !isCount(max)) {
    return null
  }
  return { items, nextCursor: cursor, total, maxConversations: max }
}

/** A stored citation: the contract, its status now and the page. It has no snippet. */
function parseStoredCitation(value: unknown): Citation | null {
  if (!isRecord(value)) {
    return null
  }
  const id = value['contract_id']
  const number = value['contract_number']
  const city = value['city_name']
  const page = value['page']
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(number) ||
    number === '' ||
    !isString(city) ||
    !(page === null || (isCount(page) && page >= 1))
  ) {
    return null
  }
  const status = isString(value['status']) ? value['status'] : null
  return { contractId: id, contractNumber: number, cityName: city, status, page, snippet: null }
}

function parseMessage(value: unknown, parseResult: ParseResult): StoredMessage | null {
  if (!isRecord(value) || !isTimestamp(value['created_at'])) {
    return null
  }
  const text = value['content']
  if (value['role'] === 'user') {
    return isString(text) ? { role: 'user', text } : null
  }
  if (value['role'] !== 'assistant') {
    return null
  }
  if (value['hidden'] === true) {
    // Whatever else came with it is dropped unread.
    return { role: 'assistant', hidden: true }
  }
  const citations = parseList(value['citations'], parseStoredCitation)
  const results = value['results']
  if (value['hidden'] !== false || !isString(text) || citations === null || !Array.isArray(results)) {
    return null
  }
  return {
    role: 'assistant',
    hidden: false,
    text,
    createdAt: value['created_at'],
    results: (results as unknown[]).map(parseResult),
    citations,
  }
}

export function parseConversation(
  body: unknown,
  parseResult: ParseResult,
): StoredConversation | null {
  if (!isRecord(body)) {
    return null
  }
  const id = body['id']
  const count = body['message_count']
  const max = body['max_messages']
  const messages = parseList(body['messages'], (item) => parseMessage(item, parseResult))
  if (!isString(id) || !isContractId(id) || !isCount(count) || !isCount(max) || messages === null) {
    return null
  }
  // A question and its answer are stored together, so a turn needs room for two.
  return { id, messages, full: count + 2 > max }
}

function deleted(path: string): Promise<ApiResult<true>> {
  return request(path, () => true as const, { method: 'DELETE' })
}

/** `parseResult` checks a stored `results` event as the stream's own are checked. */
export function conversationsPort(parseResult: ParseResult): ConversationsPort {
  return {
    list: (cursor, limit, signal) => {
      const query = new URLSearchParams({ limit: String(limit) })
      if (cursor !== null) {
        query.set('cursor', cursor)
      }
      return request(
        `${PATH}?${query.toString()}`,
        parseConversations,
        signal === undefined ? {} : { signal },
      )
    },
    // An ID that is not a UUID is never sent: it gets the answer of an unknown one.
    open: (id, signal) =>
      isContractId(id)
        ? request(
            `${PATH}/${id}`,
            (body) => parseConversation(body, parseResult),
            signal === undefined ? {} : { signal },
          )
        : Promise.resolve({ kind: 'notFound' }),
    remove: (id) =>
      isContractId(id) ? deleted(`${PATH}/${id}`) : Promise.resolve({ kind: 'notFound' }),
    removeAll: () => deleted(PATH),
  }
}
