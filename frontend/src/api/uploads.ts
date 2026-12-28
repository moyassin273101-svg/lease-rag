// Uploads (P-23, permission contract:upload; "Contracts access and upload (P-23)" in
// docs/design/frontend-api-needs.md). One PDF per request, as multipart/form-data on the page's
// own origin. The server decides everything: where the caller may upload, the size, the type and
// the limits. The checks here only save a request that would be refused anyway. Nothing of a file
// is kept by the frontend: no storage, no cache, no preview.
import { isRecord, isString, release, request, requestIdOf, type ApiResult } from './client'
import { isContractId } from './contracts'
import { API_BASE } from './health'
import { parseCity, parseList, type City } from './session'

export type UploadKind = 'new' | 'version' | 'renewal'

export const UPLOAD_KINDS: readonly UploadKind[] = ['new', 'version', 'renewal']

/** The five states of the contract. Any other code is shown with a generic text. */
export const UPLOAD_STATES = [
  'queued',
  'processing',
  'awaiting_confirmation',
  'confirmed',
  'rejected',
] as const

export interface UploadItem {
  readonly id: string
  readonly kind: UploadKind
  /** The city named at upload, or the target's city. A suggestion until confirmed. */
  readonly city: City
  /** One of `UPLOAD_STATES`; an unknown code passes through and gets a generic text. */
  readonly state: string
  /** A code, only when `state` is `rejected`. An unknown code gets a generic text. */
  readonly reasonCode: string | null
  /** What the file name suggests. Text from a file name: rendered as text only. */
  readonly showroomSuggested: string | null
  readonly createdAt: string
  /** For a version or renewal, and only while the caller can read the target. */
  readonly targetContractNumber: string | null
  /** Only after confirmation, and only while the caller can read the contract. */
  readonly contractId: string | null
}

export interface UploadsPage {
  readonly items: readonly UploadItem[]
  readonly nextCursor: string | null
  /** `Retry-After` of the answer in seconds: the pause the server asks for before the next poll. */
  readonly retryAfter: number | null
}

/** The contract's polling backoff: 2 s, 4 s, 8 s … 30 s, back to 2 s when a state changes. */
export const POLL_FIRST_MS = 2000
export const POLL_MAX_MS = 30000

/** 20 MB: the server stops reading there (413). */
export const UPLOAD_MAX_BYTES = 20 * 1024 * 1024

/** True while the state can still change without an administrator: the only reason to poll. */
export function isMoving(item: UploadItem): boolean {
  return item.state === 'queued' || item.state === 'processing'
}

function isText(value: unknown): value is string | null {
  return value === null || isString(value)
}

export function parseUpload(value: unknown): UploadItem | null {
  if (!isRecord(value)) {
    return null
  }
  const id = value['id']
  const kind = value['kind']
  const state = value['state']
  const reasonCode = value['reason_code']
  const contractId = value['contract_id']
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(kind) ||
    !(UPLOAD_KINDS as readonly string[]).includes(kind) ||
    !isString(state) ||
    !isText(reasonCode) ||
    !isText(value['showroom_suggested']) ||
    !isString(value['created_at']) ||
    !isText(value['target_contract_number']) ||
    !(contractId === null || (isString(contractId) && isContractId(contractId)))
  ) {
    return null
  }
  const city = parseCity(value['city'])
  if (city === null) {
    return null
  }
  return {
    id,
    kind: kind as UploadKind,
    city,
    state,
    // A reason belongs to a rejection only; on any other state it is not shown.
    reasonCode: state === 'rejected' ? reasonCode : null,
    showroomSuggested: value['showroom_suggested'],
    createdAt: value['created_at'],
    targetContractNumber: value['target_contract_number'],
    contractId,
  }
}

/** Whole seconds from 1 to 3600; anything else (a date, 0, text, a very long pause) is ignored. */
export function parseRetryAfter(header: string | null): number | null {
  if (header === null || !/^\d{1,4}$/.test(header.trim())) {
    return null
  }
  const seconds = Number(header.trim())
  return seconds >= 1 && seconds <= 3600 ? seconds : null
}

const LIST_MAX = 100

/**
 * The caller's own uploads, newest first. `limit` is 1 to 100: one request covers every upload
 * shown, so a page never polls per file.
 */
export async function fetchUploads(
  cursor: string | null,
  limit: number,
  signal?: AbortSignal,
): Promise<ApiResult<UploadsPage>> {
  const query = new URLSearchParams({
    limit: String(Math.min(LIST_MAX, Math.max(1, Math.trunc(limit)))),
  })
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  // Written by onHeaders: an object, so the compiler does not take the first value for the last.
  const seen: { retryAfter: number | null } = { retryAfter: null }
  const result = await request(
    `/uploads?${query.toString()}`,
    (body) => {
      if (!isRecord(body) || !isText(body['next_cursor'])) {
        return null
      }
      const items = parseList(body['items'], parseUpload)
      return items === null ? null : { items, nextCursor: body['next_cursor'] }
    },
    {
      ...(signal === undefined ? {} : { signal }),
      onHeaders: (headers) => {
        seen.retryAfter = parseRetryAfter(headers.get('Retry-After'))
      },
    },
  )
  if (result.kind === 'ok') {
    return { kind: 'ok', data: { ...result.data, retryAfter: seen.retryAfter } }
  }
  // A 429 names its pause too: the poll must not come back sooner.
  return result.kind === 'limited' && seen.retryAfter !== null
    ? { kind: 'limited', retryAfter: seen.retryAfter }
    : result
}

export type UploadField = 'file' | 'kind' | 'city_id' | 'contract_id'

const UPLOAD_FIELDS: readonly string[] = ['file', 'kind', 'city_id', 'contract_id']

export type UploadOutcome =
  /** 202: stored for checking, one job queued. */
  | { readonly kind: 'accepted'; readonly upload: UploadItem }
  /** 200: the caller already uploaded this file for the same kind and target. */
  | { readonly kind: 'existing'; readonly upload: UploadItem }
  | { readonly kind: 'unauthorized' }
  | { readonly kind: 'forbidden' }
  /** 404: the city or the target is not one the caller may upload to. One answer for every case. */
  | { readonly kind: 'notFound' }
  /** 413. */
  | { readonly kind: 'tooLarge' }
  /** 415: not declared as a PDF, or it does not begin as one. */
  | { readonly kind: 'notPdf' }
  /** 429: one of the limits; the body does not say which. */
  | { readonly kind: 'limited'; readonly retryAfter: number | null }
  /** 408: the file did not arrive within the server's time. Nothing stored; the user may try again. */
  | { readonly kind: 'timeout' }
  /** 422: the parts the server named, from the closed list. Its input is never repeated. */
  | { readonly kind: 'invalid'; readonly fields: readonly UploadField[] }
  | { readonly kind: 'error'; readonly requestId?: string }

/** What is sent: `cityId` for a new contract only, `contractId` for a version or renewal only. */
export type UploadRequest =
  | { readonly kind: 'new'; readonly file: File; readonly cityId: string }
  | { readonly kind: 'version' | 'renewal'; readonly file: File; readonly contractId: string }

const PDF_MAGIC = [0x25, 0x50, 0x44, 0x46, 0x2d] // %PDF-

/** True when the file begins as a PDF. A convenience before sending: the server checks again. */
export async function beginsAsPdf(file: Blob): Promise<boolean> {
  try {
    const head = new Uint8Array(await file.slice(0, PDF_MAGIC.length).arrayBuffer())
    return head.length === PDF_MAGIC.length && PDF_MAGIC.every((byte, index) => head[index] === byte)
  } catch {
    return false
  }
}

async function invalidFields(response: Response): Promise<UploadField[]> {
  try {
    const body: unknown = await response.json()
    const error = isRecord(body) ? body['error'] : undefined
    const details = isRecord(error) ? error['details'] : undefined
    if (!Array.isArray(details)) {
      return []
    }
    const fields: UploadField[] = []
    for (const item of details as unknown[]) {
      const field = isRecord(item) ? item['field'] : undefined
      if (isString(field) && UPLOAD_FIELDS.includes(field) && !fields.includes(field as UploadField)) {
        fields.push(field as UploadField)
      }
    }
    return fields
  } catch {
    return []
  }
}

async function errorOutcome(response: Response): Promise<UploadOutcome> {
  const requestId = await requestIdOf(response)
  return requestId === undefined ? { kind: 'error' } : { kind: 'error', requestId }
}

/**
 * POST /api/uploads. The parts are exactly the ones of the contract; an ID that is not a UUID is
 * never sent (it gets the answer the server gives an unknown one). The browser sets the multipart
 * boundary; the file part is declared `application/pdf`.
 */
export async function postUpload(upload: UploadRequest, signal?: AbortSignal): Promise<UploadOutcome> {
  const id = upload.kind === 'new' ? upload.cityId : upload.contractId
  if (!isContractId(id)) {
    return { kind: 'notFound' }
  }
  const form = new FormData()
  // Some systems give a PDF no type; the part must be declared a PDF for the server to read it.
  const file =
    upload.file.type === 'application/pdf'
      ? upload.file
      : new File([upload.file], upload.file.name, { type: 'application/pdf' })
  form.set('file', file)
  form.set('kind', upload.kind)
  form.set(upload.kind === 'new' ? 'city_id' : 'contract_id', id)

  const init: RequestInit = {
    method: 'POST',
    cache: 'no-store',
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
    body: form,
  }
  if (signal !== undefined) {
    init.signal = signal
  }
  try {
    const response = await fetch(`${API_BASE}/uploads`, init)
    try {
      return await outcomeOf(response)
    } finally {
      release(response)
    }
  } catch {
    return { kind: 'error' }
  }
}

async function outcomeOf(response: Response): Promise<UploadOutcome> {
  switch (response.status) {
    case 200:
    case 202: {
      let body: unknown
      try {
        body = await response.json()
      } catch {
        return await errorOutcome(response)
      }
      const item = parseUpload(body)
      if (item === null) {
        return await errorOutcome(response)
      }
      return { kind: response.status === 202 ? 'accepted' : 'existing', upload: item }
    }
    case 401:
      return { kind: 'unauthorized' }
    case 403:
      return { kind: 'forbidden' }
    case 404:
      return { kind: 'notFound' }
    case 408:
      return { kind: 'timeout' }
    case 413:
      return { kind: 'tooLarge' }
    case 415:
      return { kind: 'notPdf' }
    case 422:
      return { kind: 'invalid', fields: await invalidFields(response) }
    case 429:
      return { kind: 'limited', retryAfter: parseRetryAfter(response.headers.get('Retry-After')) }
    default:
      return await errorOutcome(response)
  }
}
