// Deciding an upload (P-23, permission contract:assign_city; "Deciding an upload" in
// docs/design/frontend-api-needs.md). The administrator sees the uploads that wait, accepts an
// uploaded version or rejects any upload. The server decides everything; nothing here sends the
// acting user or a permission. Nothing of an upload is stored by the frontend.
import { parseReadings, parseTerms } from './admin'
import { isRecord, isString, request, requestImage, type ApiResult } from './client'
import { isContractId } from './contracts'
import { parseCity, parseList, type City } from './session'
import { UPLOAD_KINDS, type UploadKind } from './uploads'
import type { Page, Showroom, Terms, TermsField, TermsReading } from '../ports/admin'

/** The closed list of reasons for a rejection, in the order the screen offers them. */
export const REJECT_REASONS = [
  'wrong_document',
  'wrong_target',
  'wrong_kind',
  'unreadable',
  'superseded',
  'other',
] as const

export type RejectReason = (typeof REJECT_REASONS)[number]

/** `awaiting_confirmation`: the uploads that wait, oldest first. `all`: every upload, newest first. */
export type AdminUploadsState = 'awaiting_confirmation' | 'all'

export interface Person {
  readonly id: string
  readonly displayName: string
}

export interface AdminUpload {
  readonly id: string
  /** What the uploader proposed. */
  readonly kind: UploadKind
  /** One of the uploader's five states; an unknown code gets a generic text. */
  readonly state: string
  /** Only when `state` is `rejected`. */
  readonly reasonCode: string | null
  readonly createdAt: string
  readonly uploader: Person
  /** The suggested city (`new`), or the target's city. */
  readonly city: City
  /** What the file name suggests. Text from a file name: rendered as text only. */
  readonly showroomSuggested: string | null
  /** For a version or renewal: the contract the uploader chose. */
  readonly target: { readonly contractId: string; readonly contractNumber: string; readonly city: City } | null
  /** The contract that holds the uploaded document, once loaded: the waiting contract, or the target. */
  readonly contractId: string | null
  /** The loaded document; null until it is loaded. */
  readonly document: { readonly version: number; readonly pageCount: number; readonly hasPageImages: boolean } | null
  /** `version` only: the version of the target that is current now (0 while none). */
  readonly currentVersion: number | null
  /** After an accept (`reason` null) or a reject (`reason`: the code sent). */
  readonly decision: { readonly by: Person; readonly at: string; readonly reason: string | null } | null
}

/** The single item: three more keys, set for a `version` only. */
export interface AdminUploadDetail extends AdminUpload {
  /** What the uploaded version reads. `page` is a page of the UPLOADED document. */
  readonly readings: Readonly<Record<TermsField, TermsReading | null>> | null
  /** The target's confirmed terms, to show beside the readings. */
  readonly confirmed: Terms | null
  /** `name`: the target's showroom name; `suggested`: the uploaded file's suggestion. */
  readonly showroom: Showroom | null
}

function isText(value: unknown): value is string | null {
  return value === null || isString(value)
}

function isCount(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0
}

function parsePerson(value: unknown): Person | null {
  if (!isRecord(value) || !isString(value['id']) || !isString(value['display_name'])) {
    return null
  }
  return { id: value['id'], displayName: value['display_name'] }
}

/** `undefined`: malformed. */
function parseTarget(value: unknown): AdminUpload['target'] | undefined {
  if (value === null) {
    return null
  }
  if (!isRecord(value)) {
    return undefined
  }
  const contractId = value['contract_id']
  const city = parseCity(value['city'])
  if (!isString(contractId) || !isContractId(contractId) || !isString(value['contract_number']) || city === null) {
    return undefined
  }
  return { contractId, contractNumber: value['contract_number'], city }
}

function parseDocument(value: unknown): AdminUpload['document'] | undefined {
  if (value === null) {
    return null
  }
  if (
    !isRecord(value) ||
    !isCount(value['version']) ||
    !isCount(value['page_count']) ||
    typeof value['has_page_images'] !== 'boolean'
  ) {
    return undefined
  }
  return { version: value['version'], pageCount: value['page_count'], hasPageImages: value['has_page_images'] }
}

function parseDecision(value: unknown): AdminUpload['decision'] | undefined {
  if (value === null) {
    return null
  }
  if (!isRecord(value) || !isString(value['at']) || !isText(value['reason'])) {
    return undefined
  }
  const by = parsePerson(value['by'])
  return by === null ? undefined : { by, at: value['at'], reason: value['reason'] }
}

export function parseAdminUpload(value: unknown): AdminUpload | null {
  if (!isRecord(value)) {
    return null
  }
  const id = value['id']
  const kind = value['kind']
  const state = value['state']
  const reasonCode = value['reason_code']
  const contractId = value['contract_id']
  const currentVersion = value['current_version']
  if (
    !isString(id) ||
    !isContractId(id) ||
    !isString(kind) ||
    !(UPLOAD_KINDS as readonly string[]).includes(kind) ||
    !isString(state) ||
    !isText(reasonCode) ||
    !isString(value['created_at']) ||
    !isText(value['showroom_suggested']) ||
    !(contractId === null || (isString(contractId) && isContractId(contractId))) ||
    !(currentVersion === null || isCount(currentVersion))
  ) {
    return null
  }
  const uploader = parsePerson(value['uploader'])
  const city = parseCity(value['city'])
  const target = parseTarget(value['target'])
  const document = parseDocument(value['document'])
  const decision = parseDecision(value['decision'])
  if (uploader === null || city === null || target === undefined || document === undefined || decision === undefined) {
    return null
  }
  return {
    id,
    kind: kind as UploadKind,
    state,
    reasonCode: state === 'rejected' ? reasonCode : null,
    createdAt: value['created_at'],
    uploader,
    city,
    showroomSuggested: value['showroom_suggested'],
    target,
    contractId,
    document,
    currentVersion,
    decision,
  }
}

export function parseAdminUploadDetail(value: unknown): AdminUploadDetail | null {
  const item = parseAdminUpload(value)
  if (item === null || !isRecord(value)) {
    return null
  }
  // The three keys are set for a `version` only: absent or null means there is nothing to show.
  let readings: AdminUploadDetail['readings'] = null
  if (value['readings'] !== null && value['readings'] !== undefined) {
    readings = parseReadings(value['readings'])
    if (readings === null) {
      return null
    }
  }
  let confirmed: Terms | null = null
  if (value['confirmed'] !== null && value['confirmed'] !== undefined) {
    confirmed = parseTerms(value['confirmed'])
    if (confirmed === null) {
      return null
    }
  }
  let showroom: Showroom | null = null
  const raw = value['showroom']
  if (raw !== null && raw !== undefined) {
    if (!isRecord(raw) || !isText(raw['name']) || !isText(raw['suggested'])) {
      return null
    }
    showroom = { name: raw['name'], suggested: raw['suggested'] }
  }
  return { ...item, readings, confirmed, showroom }
}

function parsePage(body: unknown): Page<AdminUpload> | null {
  if (!isRecord(body) || !isText(body['next_cursor'])) {
    return null
  }
  const items = parseList(body['items'], parseAdminUpload)
  return items === null ? null : { items, nextCursor: body['next_cursor'] }
}

const NOT_FOUND = Promise.resolve({ kind: 'notFound' } as const)
const done = (): true => true

/** The query of the list: `state` only when it is not the default, the cursor only with a value. */
export function adminUploadsQuery(state: AdminUploadsState, cursor: string | null): string {
  const query = new URLSearchParams({ limit: '20' })
  if (state !== 'awaiting_confirmation') {
    query.set('state', state)
  }
  if (cursor !== null) {
    query.set('cursor', cursor)
  }
  return query.toString()
}

/** GET /api/admin/uploads. A cursor is valid only with the `state` it came with. */
export function fetchAdminUploads(
  state: AdminUploadsState,
  cursor: string | null,
  signal?: AbortSignal,
): Promise<ApiResult<Page<AdminUpload>>> {
  return request(`/admin/uploads?${adminUploadsQuery(state, cursor)}`, parsePage, signal ? { signal } : {})
}

/**
 * GET /api/admin/uploads/{id}: one item with the readings of an uploaded version. Asked for when
 * the administrator opens an upload, never for every row: reading it is audited.
 */
export function fetchAdminUpload(id: string, signal?: AbortSignal): Promise<ApiResult<AdminUploadDetail>> {
  return isContractId(id)
    ? request(`/admin/uploads/${id}`, parseAdminUploadDetail, signal ? { signal } : {})
    : NOT_FOUND
}

/**
 * The picture of one page of THE UPLOADED document (PNG), current or not. For a version this is
 * the only way to see the waiting document: the contract's own image route keeps serving the
 * current version. Fetched only for the page shown; each picture served is audited as a read.
 */
export function fetchUploadPageImage(id: string, page: number, signal?: AbortSignal): Promise<ApiResult<Blob>> {
  return isContractId(id) && Number.isInteger(page) && page >= 1
    ? requestImage(`/admin/uploads/${id}/pages/${String(page)}/image`, signal)
    : NOT_FOUND
}

/**
 * POST /api/admin/uploads/{id}/accept (a `version` only). `currentVersion` is the one of the item
 * as shown: when it is no longer the current one the server answers 409 and nothing is resent.
 */
export function acceptUpload(id: string, currentVersion: number): Promise<ApiResult<true>> {
  return isContractId(id)
    ? request(`/admin/uploads/${id}/accept`, done, { method: 'POST', body: { current_version: currentVersion } })
    : NOT_FOUND
}

/** POST /api/admin/uploads/{id}/reject, with one code of the closed list. */
export function rejectUpload(id: string, reason: RejectReason): Promise<ApiResult<true>> {
  return isContractId(id)
    ? request(`/admin/uploads/${id}/reject`, done, { method: 'POST', body: { reason } })
    : NOT_FOUND
}
