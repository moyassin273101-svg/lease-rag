// The real chat client: POST /api/chat, read as a Server-Sent Events stream with fetch and a
// ReadableStream (EventSource cannot POST). The turns travel only in the JSON body, same origin,
// with the session cookie. Every event is checked strictly: an unknown event is ignored, a known
// event whose data does not match its shape ends the answer as an error, and nothing of it is
// rendered. The model's text is handed on as plain text only.
import type { ChatOutcome, ChatPort, ChatStreamHandlers, ChatTurn, Citation } from '../ports/chat'
import { isRecord, isString } from './client'
import { isContractId } from './contracts'
import { API_BASE } from './health'

const SAFE_REQUEST_ID = /^[A-Za-z0-9_-]{1,64}$/

function hasExactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return (
    keys.every((key) => Object.hasOwn(value, key)) &&
    Object.keys(value).every((key) => keys.includes(key))
  )
}

function safeId(value: unknown): string | undefined {
  return isString(value) && SAFE_REQUEST_ID.test(value) ? value : undefined
}

function withId<K extends 'error' | 'interrupted'>(
  kind: K,
  requestId: string | undefined,
): { kind: K; requestId?: string } {
  return requestId === undefined ? { kind } : { kind, requestId }
}

export function parseDelta(data: unknown): string | null {
  if (!isRecord(data) || !hasExactKeys(data, ['text'])) {
    return null
  }
  const text = data['text']
  return isString(text) ? text : null
}

const CITATION_KEYS = ['contract_id', 'contract_number', 'city_name', 'page', 'snippet']

function parseCitation(value: unknown): Citation | null {
  if (!isRecord(value) || !hasExactKeys(value, CITATION_KEYS)) {
    return null
  }
  const id = value['contract_id']
  const number = value['contract_number']
  const city = value['city_name']
  const page = value['page']
  const snippet = value['snippet']
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(number) ||
    number === '' ||
    !isString(city) ||
    typeof page !== 'number' ||
    !Number.isInteger(page) ||
    page < 1 ||
    !isString(snippet)
  ) {
    return null
  }
  return { contractId: id, contractNumber: number, cityName: city, page, snippet }
}

export function parseCitations(data: unknown): Citation[] | null {
  if (!Array.isArray(data)) {
    return null
  }
  const citations: Citation[] = []
  for (const item of data) {
    const citation = parseCitation(item)
    if (citation === null) {
      return null
    }
    citations.push(citation)
  }
  return citations
}

/** `done` and `error` carry a request ID; `error` also a code and a message, never shown. */
export function parseEnd(event: 'done' | 'error', data: unknown): { requestId?: string } | null {
  const keys = event === 'done' ? ['request_id'] : ['code', 'message', 'request_id']
  if (!isRecord(data) || !hasExactKeys(data, keys) || !keys.every((key) => isString(data[key]))) {
    return null
  }
  const requestId = safeId(data['request_id'])
  return requestId === undefined ? {} : { requestId }
}

interface RawEvent {
  readonly event: string
  readonly data: string
}

/** Splits a Server-Sent Events text into events; returns them and the unfinished rest. */
export function splitEvents(buffer: string): { events: RawEvent[]; rest: string } {
  // A CR at the very end may be the first half of a CRLF split across chunks: keep it back.
  const held = buffer.endsWith('\r') ? '\r' : ''
  const normalized = buffer.slice(0, buffer.length - held.length).replace(/\r\n?/g, '\n')
  const blocks = normalized.split('\n\n')
  const rest = (blocks.pop() ?? '') + held
  const events: RawEvent[] = []
  for (const block of blocks) {
    let event = 'message'
    const data: string[] = []
    for (const line of block.split('\n')) {
      if (line === '' || line.startsWith(':')) {
        continue
      }
      const colon = line.indexOf(':')
      const field = colon === -1 ? line : line.slice(0, colon)
      let value = colon === -1 ? '' : line.slice(colon + 1)
      if (value.startsWith(' ')) {
        value = value.slice(1)
      }
      if (field === 'event') {
        event = value
      } else if (field === 'data') {
        data.push(value)
      }
    }
    if (data.length > 0) {
      events.push({ event, data: data.join('\n') })
    }
  }
  return { events, rest }
}

type Step =
  | { readonly kind: 'continue' }
  | { readonly kind: 'end'; readonly outcome: ChatOutcome }

const CONTINUE: Step = { kind: 'continue' }

function handle(raw: RawEvent, handlers: ChatStreamHandlers, cited: { value: boolean }): Step {
  if (!['delta', 'citations', 'done', 'error'].includes(raw.event)) {
    return CONTINUE
  }
  let data: unknown
  try {
    data = JSON.parse(raw.data)
  } catch {
    return { kind: 'end', outcome: { kind: 'error' } }
  }
  switch (raw.event) {
    case 'delta': {
      const text = parseDelta(data)
      if (text === null) {
        return { kind: 'end', outcome: { kind: 'error' } }
      }
      handlers.onDelta(text)
      return CONTINUE
    }
    case 'citations': {
      const citations = parseCitations(data)
      if (citations === null || cited.value) {
        return { kind: 'end', outcome: { kind: 'error' } }
      }
      cited.value = true
      handlers.onCitations(citations)
      return CONTINUE
    }
    case 'done': {
      const end = parseEnd('done', data)
      return { kind: 'end', outcome: end === null ? { kind: 'error' } : { kind: 'done' } }
    }
    default: {
      const end = parseEnd('error', data)
      return {
        kind: 'end',
        outcome: end === null ? { kind: 'error' } : withId('interrupted', end.requestId),
      }
    }
  }
}

function statusOutcome(status: number, requestId: string | undefined): ChatOutcome {
  switch (status) {
    case 401:
      return { kind: 'unauthorized' }
    case 403:
      return { kind: 'forbidden' }
    case 422:
      return { kind: 'invalid' }
    case 429:
      return { kind: 'limited' }
    case 503:
      return { kind: 'unavailable' }
    default:
      return withId('error', requestId)
  }
}

async function readStream(
  response: Response,
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
  requestId: string | undefined,
): Promise<ChatOutcome> {
  if (response.body === null) {
    return withId('error', requestId)
  }
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  const cited = { value: false }
  let buffer = ''
  let received = false
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) {
        break
      }
      buffer += decoder.decode(value, { stream: true })
      const { events, rest } = splitEvents(buffer)
      buffer = rest
      for (const raw of events) {
        if (signal.aborted) {
          return { kind: 'aborted' }
        }
        const step = handle(raw, handlers, cited)
        if (step.kind === 'end') {
          return step.outcome
        }
        received ||= raw.event === 'delta'
      }
    }
  } catch {
    if (signal.aborted) {
      return { kind: 'aborted' }
    }
    return withId(received ? 'interrupted' : 'error', requestId)
  } finally {
    void reader.cancel().catch(() => undefined)
  }
  // The stream ended without `done`: the answer is incomplete.
  return withId(received ? 'interrupted' : 'error', requestId)
}

async function streamAnswer(
  turns: readonly ChatTurn[],
  handlers: ChatStreamHandlers,
  signal: AbortSignal,
): Promise<ChatOutcome> {
  let response: Response
  try {
    response = await fetch(`${API_BASE}/chat`, {
      method: 'POST',
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages: turns.map((turn) => ({ role: turn.role, content: turn.content })) }),
      signal,
    })
  } catch {
    return signal.aborted ? { kind: 'aborted' } : { kind: 'error' }
  }
  const requestId = safeId(response.headers.get('X-Request-ID'))
  if (!response.ok) {
    void response.body?.cancel().catch(() => undefined)
    return statusOutcome(response.status, requestId)
  }
  const type = response.headers.get('Content-Type') ?? ''
  if (!type.toLowerCase().startsWith('text/event-stream')) {
    void response.body?.cancel().catch(() => undefined)
    return withId('error', requestId)
  }
  return readStream(response, handlers, signal, requestId)
}

export const realChatPort: ChatPort = { mock: false, streamAnswer }
