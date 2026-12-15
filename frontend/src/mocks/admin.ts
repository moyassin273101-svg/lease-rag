// Typed stand-ins for admin endpoints that do not exist yet. Every value here is synthetic:
// no real contract number, name, e-mail, phone number, or contract text (CLAUDE.md rule 15).
// The screens that read these mocks show a "mock" badge. The endpoints the backend still has to
// provide are listed in docs/design/frontend-api-needs.md.
//
// The functions keep the eventual shape of the API client (async, returning plain data) so the
// screens can switch to `src/api/admin.ts` without changing their own structure.

export interface AdminCityRef {
  readonly id: string
  readonly code: string
  readonly nameAr: string
}

export interface CitySuggestion {
  readonly city: AdminCityRef
  /** 0 to 1, as the extraction method estimates it. */
  readonly confidence: number
  readonly method: string
}

export interface PendingContract {
  readonly id: string
  readonly contractNumber: string
  readonly pageCount: number
  readonly receivedAt: string
  readonly suggestion: CitySuggestion | null
}

export interface AdminCity extends AdminCityRef {
  readonly name: string
  readonly isSystem: boolean
  readonly variants: readonly string[]
  readonly contractCount: number
}

export interface AdminUser {
  readonly id: string
  readonly displayName: string
  readonly username: string
  readonly isActive: boolean
  readonly cities: readonly AdminCityRef[]
  readonly roles: readonly string[]
}

const RIYADH: AdminCityRef = { id: 'city-riyadh', code: 'RIYADH', nameAr: 'الرياض' }
const JEDDAH: AdminCityRef = { id: 'city-jeddah', code: 'JEDDAH', nameAr: 'جدة' }
const DAMMAM: AdminCityRef = { id: 'city-dammam', code: 'DAMMAM', nameAr: 'الدمام' }
const MAKKAH: AdminCityRef = { id: 'city-makkah', code: 'MAKKAH', nameAr: 'مكة المكرمة' }
const MADINAH: AdminCityRef = { id: 'city-madinah', code: 'MADINAH', nameAr: 'المدينة المنورة' }

/** Cities an administrator may assign. The reserved UNASSIGNED city is never among them. */
export const MOCK_ASSIGNABLE_CITIES: readonly AdminCityRef[] = [
  RIYADH,
  JEDDAH,
  DAMMAM,
  MAKKAH,
  MADINAH,
]

const MOCK_PENDING: readonly PendingContract[] = [
  {
    id: 'contract-mock-1',
    contractNumber: 'SYN-1001',
    pageCount: 12,
    receivedAt: '2026-12-10',
    suggestion: { city: RIYADH, confidence: 0.82, method: 'label_match' },
  },
  {
    id: 'contract-mock-2',
    contractNumber: 'SYN-1002',
    pageCount: 8,
    receivedAt: '2026-12-11',
    suggestion: { city: JEDDAH, confidence: 0.64, method: 'text_mentions' },
  },
  {
    id: 'contract-mock-3',
    contractNumber: 'SYN-1003',
    pageCount: 21,
    receivedAt: '2026-12-12',
    suggestion: null,
  },
]

const MOCK_CITY_LIST: readonly AdminCity[] = [
  { ...DAMMAM, name: 'Dammam', isSystem: false, variants: ['الدمام', 'دمام'], contractCount: 2 },
  { ...JEDDAH, name: 'Jeddah', isSystem: false, variants: ['جدة', 'جده'], contractCount: 3 },
  { ...MADINAH, name: 'Madinah', isSystem: false, variants: ['المدينة المنورة'], contractCount: 0 },
  { ...MAKKAH, name: 'Makkah', isSystem: false, variants: ['مكة المكرمة', 'مكة'], contractCount: 1 },
  { ...RIYADH, name: 'Riyadh', isSystem: false, variants: ['الرياض'], contractCount: 4 },
  {
    id: 'city-unassigned',
    code: 'UNASSIGNED',
    nameAr: 'غير مسندة',
    name: 'Unassigned',
    isSystem: true,
    variants: [],
    contractCount: 3,
  },
]

const MOCK_USER_LIST: readonly AdminUser[] = [
  {
    id: 'user-mock-1',
    displayName: 'مدير الدائرة (تجريبي)',
    username: 'admin_mock',
    isActive: true,
    cities: [RIYADH, JEDDAH, DAMMAM, MAKKAH, MADINAH],
    roles: ['administrator'],
  },
  {
    id: 'user-mock-2',
    displayName: 'قارئ الرياض (تجريبي)',
    username: 'riyadh_mock',
    isActive: true,
    cities: [RIYADH],
    roles: ['city_reader'],
  },
  {
    id: 'user-mock-3',
    displayName: 'قارئ غير نشط (تجريبي)',
    username: 'inactive_mock',
    isActive: false,
    cities: [JEDDAH],
    roles: ['city_reader'],
  },
  {
    id: 'user-mock-4',
    displayName: 'قارئ كل العقود (تجريبي)',
    username: 'reader_all_mock',
    isActive: true,
    cities: [],
    roles: ['reader_all'],
  },
]

export async function loadPendingCityQueue(): Promise<PendingContract[]> {
  await Promise.resolve()
  return MOCK_PENDING.map((contract) => ({ ...contract }))
}

export async function loadAdminCities(): Promise<AdminCity[]> {
  await Promise.resolve()
  return MOCK_CITY_LIST.map((city) => ({ ...city }))
}

export async function loadAdminUsers(): Promise<AdminUser[]> {
  await Promise.resolve()
  return MOCK_USER_LIST.map((user) => ({ ...user }))
}

/**
 * Stands in for `authz.assign_contract_city`, which the API does not expose yet. A real call
 * would send the contract ID in the path and the city ID in the request body; the server checks
 * `contract:assign_city` and the contract's city again.
 */
export async function confirmMockCity(
  contractId: string,
  cityId: string,
): Promise<{ contractId: string; city: AdminCityRef }> {
  await Promise.resolve()
  const contract = MOCK_PENDING.find((item) => item.id === contractId)
  const city = MOCK_ASSIGNABLE_CITIES.find((item) => item.id === cityId)
  if (contract === undefined || city === undefined) {
    throw new Error('unknown mock contract or city')
  }
  return { contractId, city }
}
