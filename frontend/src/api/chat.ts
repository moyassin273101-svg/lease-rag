// The real chat client: POST /api/chat, read as a Server-Sent Events stream with fetch and a
// ReadableStream (EventSource cannot POST). The turns travel only in the JSON body, same origin,
// with the session cookie. Every event is checked strictly: an unknown event is ignored, a known
// event whose data does not match its shape ends the answer as an error, and nothing of it is
// rendered. The model's text is handed on as plain text only.
import {
  RESULT_MAX_ROWS,
  type AppliedFilters,
  type ContractStatus,
  type ChatOutcome,
  type ChatPort,
  type ChatRequest,
  type ChatResult,
  type ChatStreamHandlers,
  type Citation,
  type RentOp,
  type ResultRow,
  type SavedState,
} from '../ports/chat'
import { isRecord, isString } from './client'
import { conversationsPort } from './conversations'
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

function isPositiveInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function isAmount(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

/** A real calendar date (`2024-02-30` and month 00 are refused; `2024-02-29` is accepted). */
function isCalendarDate(value: string): boolean {
  if (!ISO_DATE.test(value)) {
    return false
  }
  const [year, month, day] = value.split('-').map(Number) as [number, number, number]
  // setUTCFullYear keeps years below 100 as written (Date.UTC would map 0099 to 1999).
  const date = new Date(0)
  date.setUTCFullYear(year, month - 1, day)
  return (
    date.getUTCFullYear() === year && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
  )
}

function isDate(value: unknown): value is string {
  return isString(value) && isCalendarDate(value)
}

function isDateOrNull(value: unknown): value is string | null {
  return value === null || (isString(value) && isCalendarDate(value))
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
    !(page === null || isPositiveInteger(page)) ||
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

const ROW_KEYS = [
  'ref',
  'index',
  'contract_id',
  'contract_number',
  'city_name',
  'status',
  'start_date',
  'end_date',
  'annual_rent',
]
const STATUSES: readonly string[] = ['active', 'expired', 'renewed']
const OPS: readonly string[] = ['min', 'max', 'avg', 'sum']
const SAFE_REF = /^c[1-9][0-9]{0,3}$/

function parseRow(value: unknown): ResultRow | null {
  if (!isRecord(value) || !hasExactKeys(value, ROW_KEYS)) {
    return null
  }
  const ref = value['ref']
  const index = value['index']
  const id = value['contract_id']
  const number = value['contract_number']
  const city = value['city_name']
  const status = value['status']
  const start = value['start_date']
  const end = value['end_date']
  const rent = value['annual_rent']
  if (
    !isString(ref) ||
    !SAFE_REF.test(ref) ||
    !isPositiveInteger(index) ||
    !isString(id) ||
    !isContractId(id) ||
    !isString(number) ||
    number === '' ||
    !isString(city) ||
    !isString(status) ||
    !STATUSES.includes(status) ||
    !isDateOrNull(start) ||
    !isDateOrNull(end) ||
    !(rent === null || isAmount(rent))
  ) {
    return null
  }
  return {
    ref,
    index,
    contractId: id,
    contractNumber: number,
    cityName: city,
    status: status as ResultRow['status'],
    startDate: start,
    endDate: end,
    annualRent: rent,
  }
}

/** The count per status: known statuses only, whole counts that add up to the total. */
function parseByStatus(value: unknown, total: number): [ContractStatus, number][] | null {
  if (!isRecord(value)) {
    return null
  }
  const keys = Object.keys(value)
  if (keys.length === 0 || !keys.every((key) => STATUSES.includes(key))) {
    return null
  }
  const out: [ContractStatus, number][] = []
  let sum = 0
  for (const status of STATUSES) {
    const count = value[status]
    if (count === undefined) {
      continue
    }
    if (!isCount(count)) {
      return null
    }
    sum += count
    out.push([status as ContractStatus, count])
  }
  return sum === total ? out : null
}

const FILTER_DATES = ['start_from', 'start_to', 'end_from', 'end_to'] as const
const FILTER_RENTS = ['rent_min', 'rent_max'] as const
const FILTER_STATUSES = ['active', 'expired', 'renewed', 'any']

/** The applied filters of a `results` event (F-135): fixed keys only, checked; else null. */
function parseFilters(value: unknown): AppliedFilters | null {
  if (!isRecord(value) || !isFilters(value)) {
    return null
  }
  const out: { -readonly [K in keyof AppliedFilters]: AppliedFilters[K] } = {}
  if (Array.isArray(value['statuses'])) {
    out.statuses = value['statuses'] as ContractStatus[]
  } else {
    out.status = value['status'] as NonNullable<AppliedFilters['status']>
  }
  if (Array.isArray(value['cities'])) {
    out.cities = value['cities'].filter(isString)
  }
  const dates = { start_from: 'startFrom', start_to: 'startTo', end_from: 'endFrom', end_to: 'endTo' } as const
  for (const [key, name] of Object.entries(dates)) {
    const date = value[key]
    if (isString(date)) {
      out[name] = date
    }
  }
  const rents = { rent_min: 'rentMin', rent_max: 'rentMax' } as const
  for (const [key, name] of Object.entries(rents)) {
    const rent = value[key]
    if (typeof rent === 'number') {
      out[name] = rent
    }
  }
  return out
}

function isFilters(value: Record<string, unknown>): boolean {
  const allowed = ['status', 'statuses', 'cities', ...FILTER_DATES, ...FILTER_RENTS]
  if (!Object.keys(value).every((key) => allowed.includes(key))) {
    return false
  }
  // Exactly one of the two: one status (or any), or the list of a count over several.
  const status = value['status']
  const statuses = value['statuses']
  if (statuses === undefined) {
    if (!isString(status) || !FILTER_STATUSES.includes(status)) {
      return false
    }
  } else if (
    status !== undefined ||
    !Array.isArray(statuses) ||
    statuses.length < 2 ||
    new Set(statuses).size !== statuses.length ||
    !statuses.every((item) => isString(item) && STATUSES.includes(item))
  ) {
    return false
  }
  const cities = value['cities']
  if (cities !== undefined && !(Array.isArray(cities) && cities.every(isString))) {
    return false
  }
  return (
    FILTER_DATES.every((key) => value[key] === undefined || isDate(value[key])) &&
    FILTER_RENTS.every((key) => value[key] === undefined || isAmount(value[key]))
  )
}

/** A `results` event (P-19), checked field by field; anything else → null. */
export function parseResults(data: unknown): ChatResult | null {
  if (!isRecord(data)) {
    return null
  }
  const tool = data['tool']
  const keys =
    tool === 'list_contracts' || tool === 'search_passages'
      ? ['tool', 'rows']
      : ['tool', 'rows', 'summary']
  // F-135: the server's applied filters, shown read-only above the result.
  let filters: AppliedFilters | null = null
  if (Object.hasOwn(data, 'filters')) {
    filters = parseFilters(data['filters'])
    if (filters === null) {
      return null
    }
    keys.push('filters')
  }
  if (!hasExactKeys(data, keys) || !Array.isArray(data['rows'])) {
    return null
  }
  const raw: unknown[] = data['rows']
  if (raw.length > RESULT_MAX_ROWS) {
    return null
  }
  const rows: ResultRow[] = []
  for (const item of raw) {
    const row = parseRow(item)
    if (row === null) {
      return null
    }
    rows.push(row)
  }
  if (tool === 'list_contracts') {
    return { tool, rows, filters }
  }
  if (tool === 'search_passages') {
    // Sent only for a search limited to a city: the applied filters, never rows.
    return rows.length === 0 && filters !== null ? { tool, rows: [], filters } : null
  }
  const summary = data['summary']
  if (!isRecord(summary)) {
    return null
  }
  if (tool === 'count_contracts') {
    const count = summary['count']
    const withStatuses = Object.hasOwn(summary, 'by_status')
    const keys = withStatuses ? ['count', 'by_status'] : ['count']
    if (!hasExactKeys(summary, keys) || !isCount(count) || count < rows.length) {
      return null
    }
    if (!withStatuses) {
      return { tool, rows, count, filters }
    }
    const byStatus = parseByStatus(summary['by_status'], count)
    return byStatus === null ? null : { tool, rows, count, byStatus, filters }
  }
  if (tool === 'aggregate_rent') {
    const op = summary['op']
    const value = summary['value']
    const withRent = summary['contracts_with_rent']
    if (
      !hasExactKeys(summary, ['op', 'value', 'contracts_with_rent']) ||
      !isString(op) ||
      !OPS.includes(op) ||
      !(value === null || isAmount(value)) ||
      !isCount(withRent)
    ) {
      return null
    }
    return { tool, rows, op: op as RentOp, value, contractsWithRent: withRent, filters }
  }
  return null
}

/** The `saved` and `conversation_id` of a `done` event (P-24); null when they do not match. */
function parseSaved(data: Record<string, unknown>): SavedState | null {
  const saved = data['saved']
  const id = data['conversation_id']
  if (saved === true) {
    return isString(id) && isContractId(id) ? { kind: 'saved', conversationId: id } : null
  }
  if (id !== undefined) {
    return null
  }
  return saved === undefined ? { kind: 'none' } : saved === false ? { kind: 'notSaved' } : null
}

/** `done` and `error` carry a request ID; `error` also a code and a message, never shown. */
export function parseEnd(
  event: 'done' | 'error',
  data: unknown,
): { requestId?: string; saved: SavedState } | null {
  if (!isRecord(data)) {
    return null
  }
  // `done.ungrounded_numbers` (P-19, #41): an internal count, never shown or kept. Its value is
  // not checked: a count of any shape is ignored and never fails the answer.
  const keys = event === 'done' ? ['request_id'] : ['code', 'message', 'request_id']
  const optional = event === 'done' ? ['ungrounded_numbers', 'saved', 'conversation_id'] : []
  const allowed = [...keys, ...optional.filter((key) => Object.hasOwn(data, key))]
  if (!hasExactKeys(data, allowed) || !keys.every((key) => isString(data[key]))) {
    return null
  }
  const saved = parseSaved(data)
  if (saved === null) {
    return null
  }
  const requestId = safeId(data['request_id'])
  return requestId === undefined ? { saved } : { requestId, saved }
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
  if (!['delta', 'citations', 'results', 'done', 'error'].includes(raw.event)) {
    return CONTINUE
  }
  let data: unknown
  try {
    data = JSON.parse(raw.data)
  } catch {
    if (raw.event === 'results') {
      handlers.onResults(null)
      return CONTINUE
    }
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
    case 'results': {
      // A malformed result is dropped (not rendered) without failing the text answer.
      handlers.onResults(parseResults(data))
      return CONTINUE
    }
    case 'done': {
      const end = parseEnd('done', data)
      return {
        kind: 'end',
        outcome: end === null ? { kind: 'error' } : { kind: 'done', saved: end.saved },
      }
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

/** Whole seconds from `Retry-After` (1 to one day); a date or anything else is ignored. */
export function retryAfterSeconds(header: string | null): number | undefined {
  if (header === null || !/^[0-9]{1,6}$/.test(header.trim())) {
    return undefined
  }
  const seconds = Number(header.trim())
  return seconds >= 1 && seconds <= 86_400 ? seconds : undefined
}

function statusOutcome(
  status: number,
  requestId: string | undefined,
  retryAfter: string | null,
): ChatOutcome {
  switch (status) {
    case 401:
      return { kind: 'unauthorized' }
    case 403:
      return { kind: 'forbidden' }
    case 422:
      return { kind: 'invalid' }
    case 429: {
      const seconds = retryAfterSeconds(retryAfter)
      return seconds === undefined ? { kind: 'limited' } : { kind: 'limited', retryAfterSeconds: seconds }
    }
    case 503:
      return { kind: 'unavailable' }
    default:
      return withId('error', requestId)
  }
}

/** Which of the two limits a 409 names (P-24); null for any other body. The text is not read. */
async function conversationConflict(response: Response): Promise<ChatOutcome | null> {
  try {
    const body: unknown = await response.json()
    const error = isRecord(body) ? body['error'] : undefined
    const code = isRecord(error) ? error['code'] : undefined
    return code === 'conversation_limit'
      ? { kind: 'conversationLimit' }
      : code === 'conversation_full'
        ? { kind: 'conversationFull' }
        : null
  } catch {
    return null
  }
}

/** The JSON body. Without saving it has no `save` key: exactly the request of before P-24. */
function bodyOf(request: ChatRequest): unknown {
  if (!request.save) {
    return { messages: request.turns.map((turn) => ({ role: turn.role, content: turn.content })) }
  }
  const messages = [{ role: 'user', content: request.question }]
  return request.conversationId === null
    ? { messages, save: true }
    : { messages, save: true, conversation_id: request.conversationId }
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
  // Progress: a delta or a valid result. A stream that breaks after either is `interrupted`
  // (what arrived is kept, marked incomplete), not `error` (nothing shown).
  let received = false
  const tracked: ChatStreamHandlers = {
    ...handlers,
    onResults: (result) => {
      received ||= result !== null
      handlers.onResults(result)
    },
  }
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
        const step = handle(raw, tracked, cited)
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
  request: ChatRequest,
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
      body: JSON.stringify(bodyOf(request)),
      signal,
    })
  } catch {
    return signal.aborted ? { kind: 'aborted' } : { kind: 'error' }
  }
  const requestId = safeId(response.headers.get('X-Request-ID'))
  if (response.status === 409) {
    const refused = await conversationConflict(response)
    return refused ?? (signal.aborted ? { kind: 'aborted' } : withId('error', requestId))
  }
  if (response.status === 404 && request.save && request.conversationId !== null) {
    void response.body?.cancel().catch(() => undefined)
    return { kind: 'conversationGone' }
  }
  if (!response.ok) {
    void response.body?.cancel().catch(() => undefined)
    return statusOutcome(response.status, requestId, response.headers.get('Retry-After'))
  }
  const type = response.headers.get('Content-Type') ?? ''
  if (!type.toLowerCase().startsWith('text/event-stream')) {
    void response.body?.cancel().catch(() => undefined)
    return withId('error', requestId)
  }
  return readStream(response, handlers, signal, requestId)
}

export const realChatPort: ChatPort = {
  mock: false,
  streamAnswer,
  conversations: conversationsPort(parseResults),
}
