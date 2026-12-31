// The full contracts table (P-23, contract:read_details). Every value is synthetic (CLAUDE.md
// rule 15).
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import { adminContractsQuery, DEFAULT_QUERY, parseAdminContract } from '../api/adminContracts'
import { NO_UPCOMING, calls, json, jsonResponse, stubApi, type Routes } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const CITIES = 'GET /api/cities'
const LIST = 'GET /api/admin/contracts?limit=20&view=current'

const RIYADH_ID = '11111111-1111-4111-8111-111111111111'
const RIYADH = { id: RIYADH_ID, code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: '22222222-2222-4222-8222-222222222222', code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }

const CONFIRMED_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1'
const PENDING_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2'
const REVIEW_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3'
const RENEWING_ID = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4'

const CONFIRMED = {
  id: CONFIRMED_ID,
  contract_number: 'SYN-7001',
  showroom_name: 'معرض تجريبي',
  unconfirmed: [],
  city: RIYADH,
  status: 'renewed',
  renewed_by: { contract_id: RENEWING_ID, contract_number: 'SYN-7004', starts_on: '2025-01-01' },
  renewal_confirmed: true,
  effective_from: '2024-01-01',
  effective_to: '2024-12-31',
  start_hijri: '1445-06-19',
  end_hijri: null,
  annual_rent: 48000,
  end_not_stated: false,
  rent_not_stated: false,
  lessee_name: 'مستأجر تجريبي',
  unit_number: 'A-12',
  confirmation: 'confirmed',
  number_confirmed_at: '2026-12-01T08:00:00Z',
  terms_confirmed_at: '2026-12-02T09:30:00Z',
  number_confirmed_by: { id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', display_name: 'مسؤول تجريبي' },
  terms_confirmed_by: { id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', display_name: 'مسؤول تجريبي' },
  version: 2,
  version_count: 3,
  newer_version_pending: true,
  page_count: 12,
  archived: false,
  created_at: '2026-11-20T10:00:00Z',
}

const PENDING = {
  ...CONFIRMED,
  id: PENDING_ID,
  contract_number: 'DOC-7002',
  showroom_name: null,
  city: null,
  status: 'active',
  renewed_by: null,
  renewal_confirmed: false,
  effective_from: '2025-01-01',
  effective_to: null,
  unconfirmed: ['effective_from'],
  start_hijri: null,
  annual_rent: null,
  lessee_name: null,
  unit_number: null,
  confirmation: 'pending',
  number_confirmed_at: null,
  terms_confirmed_at: null,
  number_confirmed_by: null,
  terms_confirmed_by: null,
  version: 0,
  version_count: 1,
  newer_version_pending: false,
  page_count: 0,
}

const REVIEW = {
  ...CONFIRMED,
  id: REVIEW_ID,
  contract_number: 'SYN-7003',
  status: 'active',
  renewed_by: null,
  renewal_confirmed: false,
  effective_to: null,
  end_not_stated: true,
  annual_rent: null,
  rent_not_stated: true,
  confirmation: 'needs_review',
  newer_version_pending: false,
  archived: true,
}

const page = (items: unknown[], next: string | null = null, total = items.length) =>
  json({ items, next_cursor: next, total })

function meWith(permissions: string[]) {
  return { display_name: 'مسؤول تجريبي', cities: [], permissions }
}

const FULL = meWith(['contract:read_details', 'contract:assign_city', 'contract:confirm_terms'])

function routes(me: unknown, extra: Routes = {}): Routes {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(me), ...NO_UPCOMING, ...extra }
}

function open(path = '/admin/contracts') {
  window.history.replaceState(null, '', path)
  render(<App />)
}

function rowOf(cell: HTMLElement): HTMLElement {
  const row = cell.closest('tr')
  if (row === null) {
    throw new Error('no row')
  }
  return row
}

afterEach(() => {
  cleanup()
})

describe('admin contracts table: permission', () => {
  it('shows neither the tab nor the screen, and asks for nothing, without contract:read_details', async () => {
    const fetchMock = stubApi(routes(meWith(['contract:read', 'city:manage']), { 'GET /api/admin/cities': json({ items: [] }) }))
    open()
    expect(await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'كل العقود' })).not.toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('/admin/contracts'))).toBe(false)
  })

  it('a 403 from the server shows one neutral message', async () => {
    stubApi(routes(meWith(['contract:read_details']), { [LIST]: json({ error: { code: 'forbidden' } }, 403) }))
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية عرض جدول العقود.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('without a permission that reads the city list there is no city filter and no request for it', async () => {
    const fetchMock = stubApi(routes(meWith(['contract:read_details']), { [LIST]: page([CONFIRMED]) }))
    open()
    await screen.findByText('SYN-7001')
    expect(screen.queryByLabelText('المدينة')).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CITIES)
  })
})

describe('admin contracts table: rows', () => {
  it('shows every field of a confirmed contract, the unconfirmed readings marked as read', async () => {
    stubApi(routes(FULL, { [LIST]: page([CONFIRMED], null, 41), [CITIES]: json({ items: [RIYADH, JEDDAH] }) }))
    open()
    const row = rowOf(await screen.findByText('SYN-7001'))
    expect(within(row).getByRole('link', { name: 'SYN-7001' })).toHaveAttribute('href', `/contracts/${CONFIRMED_ID}`)
    expect(row).toHaveTextContent('معرض تجريبي')
    expect(row).toHaveTextContent('الرياض')
    expect(row).toHaveTextContent('منتهي — تم تجديده')
    expect(within(row).getByRole('link', { name: 'SYN-7004' })).toHaveAttribute('href', `/contracts/${RENEWING_ID}`)
    expect(row).toHaveTextContent('مؤكد')
    expect(row).toHaveTextContent('١ يناير ٢٠٢٤')
    expect(row).toHaveTextContent('٣١ ديسمبر ٢٠٢٤')
    expect(row).toHaveTextContent('٤٨٬٠٠٠ ريال')
    // The readings nobody confirmed say so.
    expect(row).toHaveTextContent('مستأجر تجريبي (كما قُرئ من المستند)')
    expect(row).toHaveTextContent('A-12 (كما قُرئ من المستند)')
    expect(row).toHaveTextContent('1445-06-19')
    expect(row).toHaveTextContent('٢ من ٣ — توجد نسخة أحدث لم تُعالج بعد')
    expect(row).toHaveTextContent('١٢')
    expect(row).toHaveTextContent('٢ ديسمبر ٢٠٢٦ — مسؤول تجريبي')
    expect(row).toHaveTextContent('٢٠ نوفمبر ٢٠٢٦')
    expect(screen.getByText('عدد العقود المطابقة: ٤١، المعروض منها: ١')).toBeInTheDocument()
  })

  it('a waiting contract has no city, no link to a contract page, and its date is marked unconfirmed', async () => {
    stubApi(routes(FULL, { [LIST]: page([PENDING]), [CITIES]: json({ items: [RIYADH] }) }))
    open()
    const row = rowOf(await screen.findByText('DOC-7002'))
    expect(within(row).queryByRole('link', { name: 'DOC-7002' })).not.toBeInTheDocument()
    expect(row).toHaveTextContent('بانتظار المدينة')
    expect(row).toHaveTextContent('بانتظار المدينة والرقم')
    expect(row).toHaveTextContent('مستخرج آليًا — غير مؤكد')
    expect(row).toHaveTextContent('لم تُعالج أي نسخة بعد')
    expect(within(row).getByRole('link', { name: 'تأكيد المدينة والرقم للعقد DOC-7002' })).toHaveAttribute(
      'href',
      '/admin/pending',
    )
    expect(within(row).queryByRole('link', { name: /تأكيد أو تصحيح الشروط/ })).not.toBeInTheDocument()
  })

  it('shows «غير مذكور في العقد» for the marks of P-21, and the mark of a hidden contract', async () => {
    stubApi(routes(FULL, { [LIST]: page([REVIEW]), [CITIES]: json({ items: [] }) }))
    open()
    const row = rowOf(await screen.findByText('SYN-7003'))
    expect(row).toHaveTextContent('يحتاج مراجعة')
    expect(row).toHaveTextContent('عقد مخفي')
    expect(within(row).getAllByText('غير مذكور في العقد')).toHaveLength(2)
    expect(within(row).getByRole('link', { name: 'تأكيد أو تصحيح الشروط للعقد SYN-7003' })).toHaveAttribute(
      'href',
      `/admin/terms?contract=${REVIEW_ID}`,
    )
  })

  it('offers only the actions the permissions of /me cover', async () => {
    stubApi(routes(meWith(['contract:read_details']), { [LIST]: page([PENDING, REVIEW]) }))
    open()
    await screen.findByText('SYN-7003')
    expect(screen.queryByRole('link', { name: /تأكيد المدينة والرقم/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /تأكيد أو تصحيح الشروط/ })).not.toBeInTheDocument()
  })

  it('a malformed row makes the whole answer an error: nothing of it is shown', async () => {
    stubApi(
      routes(FULL, {
        [LIST]: json(
          { items: [CONFIRMED, { ...REVIEW, confirmation: 'approved' }], next_cursor: null, total: 2 },
          200,
        ),
        [CITIES]: json({ items: [] }),
      }),
    )
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تحميل جدول العقود.')
    expect(screen.queryByText('SYN-7001')).not.toBeInTheDocument()
  })
})

describe('admin contracts table: filters, order and pages', () => {
  const FILTERED = `GET /api/admin/contracts?${new URLSearchParams({
    limit: '20',
    view: 'current',
    city_id: RIYADH_ID,
    status: 'active',
    confirmation: 'needs_review',
    q: 'معرض 7',
    sort: '-annual_rent',
  }).toString()}`

  it('sends exactly the chosen filters and order, and shows what the server returns', async () => {
    const fetchMock = stubApi(
      routes(FULL, {
        [LIST]: page([CONFIRMED, REVIEW]),
        [CITIES]: json({ items: [RIYADH, JEDDAH] }),
        [FILTERED]: page([REVIEW], null, 1),
      }),
    )
    open()
    await screen.findByText('SYN-7001')
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: '  معرض 7 ' } })
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    fireEvent.change(screen.getByLabelText('الحالة'), { target: { value: 'active' } })
    fireEvent.change(screen.getByLabelText('حالة التأكيد'), { target: { value: 'needs_review' } })
    fireEvent.change(screen.getByLabelText('الترتيب حسب'), { target: { value: 'annual_rent' } })
    fireEvent.change(screen.getByLabelText('اتجاه الترتيب'), { target: { value: 'desc' } })
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))

    expect(await screen.findByText('عدد العقود المطابقة: ١، المعروض منها: ١')).toBeInTheDocument()
    expect(screen.queryByText('SYN-7001')).not.toBeInTheDocument()
    expect(screen.getByText('SYN-7003')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(FILTERED)
    // The typed text is in the query of the request only: not in the page's own address.
    expect(window.location.search).toBe('')
  })

  it('the next page carries the cursor with the same filters, and rows are appended', async () => {
    const NEXT = 'GET /api/admin/contracts?limit=20&cursor=c2&view=archive&status=expired'
    const fetchMock = stubApi(
      routes(FULL, {
        [LIST]: page([CONFIRMED]),
        [CITIES]: json({ items: [] }),
        'GET /api/admin/contracts?limit=20&view=archive&status=expired': page([CONFIRMED], 'c2', 2),
        [NEXT]: page([REVIEW], null, 2),
      }),
    )
    open()
    await screen.findByText('SYN-7001')
    fireEvent.change(screen.getByLabelText('الحالة'), { target: { value: 'expired' } })
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    expect(await screen.findByText('SYN-7003')).toBeInTheDocument()
    expect(screen.getByText('SYN-7001')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    expect(calls(fetchMock)).toContain(NEXT)
    expect(screen.getByText('عدد العقود المطابقة: ٢، المعروض منها: ٢')).toBeInTheDocument()
  })

  it('a further page answered 401 after the table was left does not end the session', async () => {
    let late: (response: Response) => void = () => undefined
    const fetchMock = stubApi(
      routes(meWith(['contract:read', 'contract:read_details']), {
        [LIST]: page([CONFIRMED], 'c2', 2),
        'GET /api/admin/contracts?limit=20&cursor=c2&view=current': () => new Promise<Response>((resolve) => { late = resolve }),
        'GET /api/contracts?limit=20&view=current': json({ items: [], next_cursor: null }),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    fireEvent.click(within(screen.getByRole('navigation', { name: 'التنقل الرئيسي' })).getByRole('link', { name: 'العقود' }))
    await screen.findByText('لا توجد عقود سارية متاحة لك.')
    late(new Response(null, { status: 401 }))
    await new Promise((resolve) => setTimeout(resolve, 20))
    // Still signed in: the login screen would have asked for the development users.
    expect(screen.getByText('لا توجد عقود سارية متاحة لك.')).toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('/auth/'))).toBe(false)
  })

  it('a 422 says the filters were refused and repeats nothing typed', async () => {
    const Q = `GET /api/admin/contracts?${new URLSearchParams({ limit: '20', view: 'current', q: 'نص مرفوض' }).toString()}`
    stubApi(
      routes(FULL, {
        [LIST]: page([CONFIRMED]),
        [CITIES]: json({ items: [] }),
        [Q]: json({ error: { code: 'validation_error', message: 'x', request_id: 'r1' } }, 422),
      }),
    )
    open()
    await screen.findByText('SYN-7001')
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'نص مرفوض' } })
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('رفض الخادم المرشحات')
    expect(alert).not.toHaveTextContent('نص مرفوض')
  })

  // The e2e stack runs with a raised general limit (ci.yml, e2e job), so no browser scenario
  // meets this answer any more: this is the test that keeps it covered.
  it('a 429 says to wait, shows no rows, and the table recovers when the filters are applied again', async () => {
    let limited = true
    const fetchMock = stubApi(
      routes(FULL, {
        [LIST]: () => (limited ? jsonResponse({ error: { code: 'too_many_requests' } }, 429) : jsonResponse({ items: [CONFIRMED], next_cursor: null, total: 1 })),
        [CITIES]: json({ items: [] }),
      }),
    )
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    // No retry of its own: one request for the list so far.
    expect(calls(fetchMock).filter((call) => call === LIST)).toHaveLength(1)

    limited = false
    fireEvent.click(screen.getByRole('button', { name: 'تطبيق' }))
    expect(await screen.findByText('SYN-7001')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('عدد العقود المطابقة: ١، المعروض منها: ١')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === LIST)).toHaveLength(2)
  })

  it('a failed city list leaves the table usable without the city filter', async () => {
    stubApi(routes(FULL, { [LIST]: page([CONFIRMED]), [CITIES]: json({ error: {} }, 403) }))
    open()
    expect(await screen.findByText('SYN-7001')).toBeInTheDocument()
    expect(screen.queryByLabelText('المدينة')).not.toBeInTheDocument()
  })
})

describe('admin contracts: query string and parser', () => {
  it('leaves out the default order and every filter that is not set', () => {
    expect(adminContractsQuery(DEFAULT_QUERY, null)).toBe('limit=20&view=current')
    expect(adminContractsQuery({ ...DEFAULT_QUERY, descending: true }, 'abc')).toBe(
      'limit=20&cursor=abc&view=current&sort=-contract_number',
    )
    expect(adminContractsQuery({ ...DEFAULT_QUERY, sort: 'created_at' }, null)).toBe('limit=20&view=current&sort=created_at')
  })

  it.each([
    ['a status that is not text', { status: 7 }],
    ['an unknown confirmation', { confirmation: 'done' }],
    ['a rent that is not a number', { annual_rent: '48000' }],
    ['a negative rent', { annual_rent: -1 }],
    ['a missing mark', { end_not_stated: undefined }],
    ['a city that is not a city', { city: { id: RIYADH_ID } }],
    ['an unconfirmed flag on an empty value', { effective_to: null, unconfirmed: ['effective_to'] }],
    ['an unknown unconfirmed name', { unconfirmed: ['annual_rent'] }],
    ['a confirmer without a name', { terms_confirmed_by: { id: 'x' } }],
    ['a renewed_by that is not a contract', { renewed_by: { contract_id: 'nope', contract_number: 'SYN-1' } }],
    ['a renewed_by without its start', { renewed_by: { contract_id: RENEWING_ID, contract_number: 'SYN-1' } }],
    ['a missing renewal_confirmed', { renewal_confirmed: undefined }],
    ['a negative version', { version: -1 }],
    ['an ID that is not a UUID', { id: '7' }],
    ['a missing created_at', { created_at: null }],
  ])('refuses %s', (_name, change) => {
    expect(parseAdminContract({ ...CONFIRMED, ...change })).toBeNull()
  })

  it('ignores a key it does not know', () => {
    expect(parseAdminContract({ ...CONFIRMED, later: { x: 1 } })).toEqual(parseAdminContract(CONFIRMED))
  })

  it('accepts the documented item', () => {
    expect(parseAdminContract(CONFIRMED)).toMatchObject({ contractNumber: 'SYN-7001', versionCount: 3 })
    expect(parseAdminContract(PENDING)).toMatchObject({ city: null, confirmation: 'pending' })
  })
})
