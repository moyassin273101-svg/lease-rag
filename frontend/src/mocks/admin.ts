// A development stand-in for the admin API, used only by `npm run dev` with VITE_ADMIN_MOCK=1
// (src/ports/admin.ts). Every value is synthetic: no real contract number, name, or contract text
// (CLAUDE.md rule 15). It keeps the shapes and status codes of the real routes, so the screens
// can be tried without a backend; the screens label its data as sample data.
import type { ApiResult } from '../api/client'
import type { City } from '../api/session'
import type {
  AdminCity,
  AdminPort,
  AdminUser,
  AttentionItem,
  ContractTerms,
  PendingContract,
  TermsQueueItem,
} from '../ports/admin'

const city = (id: string, code: string, name: string, nameAr: string): City => ({
  id,
  code,
  name,
  nameAr,
})

const RIYADH = city('00000000-0000-4000-8000-000000000001', 'RIYADH', 'Riyadh', 'الرياض')
const JEDDAH = city('00000000-0000-4000-8000-000000000002', 'JEDDAH', 'Jeddah', 'جدة')
const DAMMAM = city('00000000-0000-4000-8000-000000000003', 'DAMMAM', 'Dammam', 'الدمام')
const UNASSIGNED = city('00000000-0000-4000-8000-000000000009', 'UNASSIGNED', 'Unassigned', 'غير مسندة')

let cities: AdminCity[] = [
  { ...DAMMAM, isSystem: false, isActive: true, variants: ['دمام'] },
  { ...JEDDAH, isSystem: false, isActive: true, variants: ['جده'] },
  { ...RIYADH, isSystem: false, isActive: true, variants: [] },
  { ...UNASSIGNED, isSystem: true, isActive: true, variants: [] },
]

let pending: PendingContract[] = [
  {
    id: '00000000-0000-4000-8000-000000000101',
    contractNumber: 'DOC-MOCK-1',
    pageCount: 12,
    receivedAt: '2026-12-10',
    suggestion: { city: RIYADH, confidence: 0.82, method: 'label_anchor' },
    numberReading: { value: 'SYN-1001', page: 1, confidence: 0.9 },
  },
  {
    id: '00000000-0000-4000-8000-000000000102',
    contractNumber: 'DOC-MOCK-2',
    pageCount: 8,
    receivedAt: '2026-12-11',
    suggestion: null,
    numberReading: null,
  },
]

const attention: AttentionItem[] = [
  {
    contractId: '00000000-0000-4000-8000-000000000201',
    contractNumber: 'SYN-2001',
    city: JEDDAH,
    version: 2,
    reason: 'no_searchable_text',
    since: '2026-12-12T08:00:00Z',
  },
]

let users: AdminUser[] = [
  {
    id: '00000000-0000-4000-8000-000000000301',
    displayName: 'قارئ الرياض (تجريبي)',
    isActive: true,
    cities: [RIYADH],
    roles: ['city_reader'],
    canUpload: false,
  },
  {
    id: '00000000-0000-4000-8000-000000000302',
    displayName: 'قارئ غير نشط (تجريبي)',
    isActive: false,
    cities: [JEDDAH],
    roles: ['city_reader'],
    canUpload: false,
  },
]

const ok = <T>(data: T): Promise<ApiResult<T>> => Promise.resolve({ kind: 'ok', data })
const fail = <T>(kind: 'notFound' | 'conflict' | 'invalid'): Promise<ApiResult<T>> =>
  Promise.resolve({ kind })

// Terms (P-21): one never confirmed, one that needs review. Synthetic numbers and text only.
const TERMS_A = '00000000-0000-4000-8000-000000000201'
const TERMS_B = '00000000-0000-4000-8000-000000000202'
let termsQueue: TermsQueueItem[] = [
  { id: TERMS_A, contractNumber: 'SYN-MOCK-201', city: RIYADH, state: 'unconfirmed' },
  { id: TERMS_B, contractNumber: 'SYN-MOCK-202', city: JEDDAH, state: 'needs_review' },
]
const termsById: Record<string, ContractTerms> = {
  [TERMS_A]: {
    contractNumber: 'SYN-MOCK-201',
    confirmed: null,
    confirmedAt: null,
    needsReview: false,
    readings: {
      start_date: { value: '2025-01-01', page: 1, confidence: 0.9 },
      end_date: { value: '2025-12-31', page: 1, confidence: 0.85 },
      annual_rent: { value: '48000', page: 2, confidence: 0.7 },
      start_hijri: null,
      end_hijri: null,
    },
    showroom: { name: null, suggested: 'معرض الحمراء' },
    version: 'mockversionmockversionmockvers01',
  },
  [TERMS_B]: {
    contractNumber: 'SYN-MOCK-202',
    confirmed: {
      startDate: '2024-03-01',
      endDate: null,
      annualRent: 60000,
      startHijri: null,
      endHijri: null,
      endNotStated: true,
      rentNotStated: false,
    },
    confirmedAt: '2026-11-01T09:00:00Z',
    needsReview: true,
    readings: {
      start_date: { value: '2024-03-01', page: 1, confidence: 0.9 },
      end_date: { value: '2026-02-28', page: 3, confidence: 0.6 },
      annual_rent: { value: '62000', page: 2, confidence: 0.6 },
      start_hijri: null,
      end_hijri: null,
    },
    showroom: { name: 'معرض الشاطئ', suggested: 'معرض الشاطئ الجديد' },
    version: 'mockversionmockversionmockvers02',
  },
}

export const mockAdminPort: AdminPort = {
  mock: true,
  listPending: () => ok({ items: [...pending], nextCursor: null }),
  confirmPending: (contractId, body) => {
    const target = cities.find((item) => item.id === body.cityId && item.isActive && !item.isSystem)
    if (!pending.some((item) => item.id === contractId) || target === undefined) {
      return fail('notFound')
    }
    if (body.contractNumber.startsWith('DOC-')) {
      return fail('invalid')
    }
    pending = pending.filter((item) => item.id !== contractId)
    return ok(true)
  },
  listAttention: () => ok({ items: [...attention], nextCursor: null }),
  listAssignableCities: () =>
    ok(cities.filter((item) => item.isActive && !item.isSystem).map(({ id, code, name, nameAr }) => ({ id, code, name, nameAr }))),
  listAdminCities: () => ok([...cities]),
  createCity: (created) => {
    if (cities.some((item) => item.code === created.code)) {
      return fail('conflict')
    }
    const added: AdminCity = {
      id: `00000000-0000-4000-8000-${String(400 + cities.length).padStart(12, '0')}`,
      ...created,
      isSystem: false,
      isActive: true,
      variants: [],
    }
    cities = [...cities, added]
    return ok(added)
  },
  updateCity: (cityId, change) => {
    const current = cities.find((item) => item.id === cityId && !item.isSystem)
    if (current === undefined) {
      return fail('notFound')
    }
    const updated: AdminCity = {
      ...current,
      ...(change.name === undefined ? {} : { name: change.name }),
      ...(change.nameAr === undefined ? {} : { nameAr: change.nameAr }),
      ...(change.isActive === undefined ? {} : { isActive: change.isActive }),
      variants: [...current.variants, ...(change.addVariants ?? [])],
    }
    cities = cities.map((item) => (item.id === cityId ? updated : item))
    return ok(updated)
  },
  listUsers: () => ok([...users]),
  updateUser: (userId, change) => {
    const current = users.find((item) => item.id === userId)
    if (current === undefined) {
      return fail('notFound')
    }
    const updated: AdminUser = {
      ...current,
      ...(change.isActive === undefined ? {} : { isActive: change.isActive }),
      ...(change.canUpload === undefined ? {} : { canUpload: change.canUpload }),
      ...(change.cityIds === undefined
        ? {}
        : { cities: cities.filter((item) => change.cityIds?.includes(item.id)) }),
    }
    users = users.map((item) => (item.id === userId ? updated : item))
    return ok(updated)
  },
  setTemporaryPassword: (userId, loginName) => {
    if (!users.some((item) => item.id === userId)) {
      return fail('notFound')
    }
    // A random sample value (development mock only; never a real password).
    const bytes = crypto.getRandomValues(new Uint8Array(9))
    const temporaryPassword = `mock-${[...bytes].map((byte) => byte.toString(16).padStart(2, '0')).join('')}`
    return ok({ loginName: loginName.trim().toLowerCase(), temporaryPassword })
  },
  // A gray sample page with its number; pages after the third have no picture (a 404).
  getPageImage: (_contractId, page) =>
    page > 3
      ? fail('notFound')
      : ok(
          new Blob(
            [
              `<svg xmlns="http://www.w3.org/2000/svg" width="620" height="877"><rect width="620" height="877" fill="#ddd"/><text x="310" y="440" font-size="48" text-anchor="middle">${String(page)}</text></svg>`,
            ],
            { type: 'image/svg+xml' },
          ),
        ),
  listTerms: () => ok({ items: [...termsQueue], nextCursor: null }),
  getTerms: (contractId) => {
    const terms = termsById[contractId]
    if (terms !== undefined) {
      return ok(terms)
    }
    // A pending contract: nothing confirmed yet, one sample reading.
    const waiting = pending.find((item) => item.id === contractId)
    return waiting === undefined
      ? fail('notFound')
      : ok({
          contractNumber: waiting.contractNumber,
          confirmed: null,
          confirmedAt: null,
          needsReview: false,
          readings: {
            start_date: { value: '2025-06-01', page: 1, confidence: 0.8 },
            end_date: null,
            annual_rent: null,
            start_hijri: null,
            end_hijri: null,
          },
          showroom: { name: null, suggested: null },
          version: 'mockversionmockversionmockvers00',
        })
  },
  saveTerms: (contractId, terms) => {
    const current = termsById[contractId]
    if (current === undefined) {
      return fail('notFound')
    }
    termsById[contractId] = {
      ...current,
      showroom:
        current.showroom === null || terms.showroomName === undefined
          ? current.showroom
          : { ...current.showroom, name: terms.showroomName },
      confirmed: terms,
      confirmedAt: new Date().toISOString(),
      needsReview: false,
    }
    termsQueue = termsQueue.filter((item) => item.id !== contractId)
    return ok(true as const)
  },
}
