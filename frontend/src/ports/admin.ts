// The admin port: the routes of src/lease_rag/api/admin.py (P-15 PR-2; the "As built by the
// backend" table in docs/design/frontend-api-needs.md). Every build uses the real client
// (`src/api/admin.ts`). A development server started with VITE_ADMIN_MOCK=1 uses the typed mock
// in `src/mocks/admin.ts` instead; that import sits behind `import.meta.env.DEV`, so in a
// production build it is dead code and no mock module or synthetic record reaches `dist/` (F-70).
//
// Nothing here sends the acting user, a role, or a permission: the server takes them from the
// session and checks every route again.
import type { ApiResult } from '../api/client'
import type { City } from '../api/session'

export interface Page<T> {
  readonly items: readonly T[]
  /** Opaque; passed back as `cursor` for the next page. `null` on the last page. */
  readonly nextCursor: string | null
}

export interface CitySuggestion {
  readonly city: City
  /** 0 to 1, as the extraction method estimates it. */
  readonly confidence: number
  /** The stored method code, for example `label_anchor`. */
  readonly method: string
}

/** The contract number as read from the document, for the administrator to confirm or fix. */
export interface NumberReading {
  readonly value: string
  readonly page: number
  readonly confidence: number
}

export interface PendingContract {
  readonly id: string
  /** The provisional `DOC-…` number until the confirmation replaces it. */
  readonly contractNumber: string
  readonly pageCount: number
  readonly receivedAt: string
  readonly suggestion: CitySuggestion | null
  readonly numberReading: NumberReading | null
}

export interface ConfirmPending {
  readonly cityId: string
  readonly contractNumber: string
  /** The contract this one renews (#26). Sent only when given. */
  readonly renewsContractId?: string
  /** The terms and the `version` of GET terms they were based on: always together (P-21). */
  readonly terms?: { readonly terms: Terms; readonly version: string }
}

export interface AttentionItem {
  readonly contractId: string
  readonly contractNumber: string
  readonly city: City
  readonly version: number
  /** A code: `no_searchable_text`, or the error class of the last attempt. */
  readonly reason: string
  readonly since: string
}

export interface AdminCity extends City {
  readonly isSystem: boolean
  readonly isActive: boolean
  readonly variants: readonly string[]
}

export interface NewCity {
  readonly code: string
  readonly name: string
  readonly nameAr: string
}

/** Only the given fields are sent. Variants are only added (OPEN-5). */
export interface CityChange {
  readonly name?: string
  readonly nameAr?: string
  readonly isActive?: boolean
  readonly addVariants?: readonly string[]
}

export interface AdminUser {
  readonly id: string
  readonly displayName: string
  readonly isActive: boolean
  readonly cities: readonly City[]
  /** Display names. Access is decided by permissions on the server. */
  readonly roles: readonly string[]
  /**
   * P-23: the user holds the upload grant (`can_upload`). Null when the server does not report
   * it (an API from before P-23): the screen then offers no upload switch.
   */
  readonly canUpload: boolean | null
}

/**
 * `isActive` and `canUpload` need user:manage; `cityIds` (the full set after the change)
 * user:manage_cities.
 */
export interface UserChange {
  readonly isActive?: boolean
  readonly cityIds?: readonly string[]
  /** P-23: true gives the upload grant, false takes it away. */
  readonly canUpload?: boolean
}

/** POST /admin/users/{id}/password (user:manage). Shown once; never stored or logged. */
export interface TemporaryPassword {
  readonly loginName: string
  readonly temporaryPassword: string
}

/** The server's login-name rule (lower case after trimming). */
export const LOGIN_NAME = /^[a-z0-9_.-]{3,64}$/

/**
 * Contract terms an administrator confirms (P-21, F-139; "Contract terms" in
 * docs/design/frontend-api-needs.md). Dates are `YYYY-MM-DD`. `endDate` / `annualRent` are null
 * only with their «غير مذكور في العقد» mark, and a value only without it.
 */
export interface Terms {
  readonly startDate: string
  readonly endDate: string | null
  /** Riyals, at most two decimals, 0 or more. */
  readonly annualRent: number | null
  readonly startHijri: string | null
  readonly endHijri: string | null
  readonly endNotStated: boolean
  readonly rentNotStated: boolean
  /**
   * P-22: sent only when the server reported a showroom (`ContractTerms.showroom`); text sets the
   * name, null clears it. Absent: the body has no key and the server keeps the name.
   */
  readonly showroomName?: string | null
}

/** P-22: the contract's showroom name and what the current file name suggests. */
export interface Showroom {
  readonly name: string | null
  readonly suggested: string | null
}

export const SHOWROOM_MAX = 120

export type TermsField = 'start_date' | 'end_date' | 'annual_rent' | 'start_hijri' | 'end_hijri'

export const TERMS_FIELDS: readonly TermsField[] = ['start_date', 'end_date', 'annual_rent', 'start_hijri', 'end_hijri']

/** What extraction read from the current version, and the page to show beside it. */
export interface TermsReading {
  /** Text as read: dates `YYYY-MM-DD`, the rent digits only. */
  readonly value: string
  readonly page: number
  readonly confidence: number
}

/** `unconfirmed`: never confirmed. `needs_review` («يحتاج مراجعة»): a later reading differs. */
export type TermsState = 'unconfirmed' | 'needs_review'

export interface TermsQueueItem {
  readonly id: string
  readonly contractNumber: string
  readonly city: City
  readonly state: TermsState
}

export interface ContractTerms {
  readonly contractNumber: string
  readonly confirmed: Terms | null
  readonly confirmedAt: string | null
  readonly needsReview: boolean
  readonly readings: Readonly<Record<TermsField, TermsReading | null>>
  /** Null when the server sends no `showroom` key (before P-22): the field is then not shown. */
  readonly showroom: Showroom | null
  /**
   * Opaque (32 characters): the state shown. Sent back unchanged with the confirmation; a stale
   * one is a 409. Never built or changed here.
   */
  readonly version: string
}

/** The server's reason rule for changing a confirmed value: 3 to 300 characters. */
export const REASON_MIN = 3
export const REASON_MAX = 300

export interface AdminPort {
  /** True for the development mock: the screens then label their data as sample data. */
  readonly mock: boolean
  readonly listPending: (
    cursor: string | null,
    signal?: AbortSignal,
  ) => Promise<ApiResult<Page<PendingContract>>>
  readonly confirmPending: (contractId: string, body: ConfirmPending) => Promise<ApiResult<true>>
  readonly listAttention: (
    cursor: string | null,
    signal?: AbortSignal,
  ) => Promise<ApiResult<Page<AttentionItem>>>
  /** Active cities a contract can be confirmed into, without the reserved one. */
  readonly listAssignableCities: (signal?: AbortSignal) => Promise<ApiResult<City[]>>
  readonly listAdminCities: (signal?: AbortSignal) => Promise<ApiResult<AdminCity[]>>
  readonly createCity: (city: NewCity) => Promise<ApiResult<AdminCity>>
  readonly updateCity: (cityId: string, change: CityChange) => Promise<ApiResult<AdminCity>>
  readonly listUsers: (signal?: AbortSignal) => Promise<ApiResult<AdminUser[]>>
  readonly updateUser: (userId: string, change: UserChange) => Promise<ApiResult<AdminUser>>
  /** Sets the login name and a server-made temporary password; every session of the user ends. */
  readonly setTemporaryPassword: (
    userId: string,
    loginName: string,
  ) => Promise<ApiResult<TemporaryPassword>>
  /** Contracts whose terms wait for an administrator (contract:confirm_terms). */
  readonly listTerms: (
    cursor: string | null,
    signal?: AbortSignal,
  ) => Promise<ApiResult<Page<TermsQueueItem>>>
  readonly getTerms: (contractId: string, signal?: AbortSignal) => Promise<ApiResult<ContractTerms>>
  /**
   * `reason` is sent only when given; the server requires it when a confirmed value changes.
   * `version` is the one GET terms returned, unchanged.
   */
  readonly saveTerms: (
    contractId: string,
    terms: Terms,
    reason: string | null,
    version: string,
  ) => Promise<ApiResult<true>>
  /**
   * The picture of one page of the contract's current document (F-141), PNG. One `notFound` for
   * every reason there is none. Fetched only for the page shown: each one is audited as a read.
   */
  readonly getPageImage: (
    contractId: string,
    page: number,
    signal?: AbortSignal,
  ) => Promise<ApiResult<Blob>>
}

export async function loadAdminPort(): Promise<AdminPort | null> {
  if (import.meta.env.DEV && import.meta.env.VITE_ADMIN_MOCK === '1') {
    const mock = await import('../mocks/admin')
    return mock.mockAdminPort
  }
  const real = await import('../api/admin')
  return real.realAdminPort
}
