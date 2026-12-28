import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import {
  calls,
  empty,
  json,
  jsonResponse,
  png,
  stubApi,
  stubObjectUrls,
  urlOf,
  type Handler,
  type Routes,
} from '../test/stubApi'

// Every value is synthetic (CLAUDE.md rule 15).
const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const DEV_USERS = 'GET /api/auth/dev-users'
const PENDING = 'GET /api/admin/pending?limit=20'
const ATTENTION = 'GET /api/admin/needs-attention?limit=20'
const CITIES = 'GET /api/cities'
const ADMIN_CITIES = 'GET /api/admin/cities'
const USERS = 'GET /api/admin/users'

const CONTRACT_ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d1e'
const CONFIRM = `POST /api/admin/pending/${CONTRACT_ID}/confirm`
const PENDING_TERMS_GET = `GET /api/admin/contracts/${CONTRACT_ID}/terms`
const PAGE_IMAGE = (n: number) => `GET /api/contracts/${CONTRACT_ID}/pages/${String(n)}/image`
const TERMS_VERSION = 'pendingversionpendingversion0001'
const PENDING_TERMS = {
  contract_number: 'DOC-0001',
  confirmed: null,
  confirmed_at: null,
  needs_review: false,
  readings: {
    start_date: { value: '2025-01-01', page: 1, confidence: 0.9 },
    end_date: { value: '2025-12-31', page: 1, confidence: 0.9 },
    annual_rent: { value: '48000', page: 2, confidence: 0.8 },
    start_hijri: null,
    end_hijri: null,
  },
  version: TERMS_VERSION,
}
// The terms the first confirmation sends with city and number (P-21), from the readings above.
const SENT_TERMS = {
  terms: {
    start_date: '2025-01-01',
    end_date: '2025-12-31',
    annual_rent: 48000,
    start_hijri: null,
    end_hijri: null,
    end_not_stated: false,
    rent_not_stated: false,
  },
  terms_version: TERMS_VERSION,
}
const RIYADH_ID = '11111111-1111-4111-8111-111111111111'
const JEDDAH_ID = '22222222-2222-4222-8222-222222222222'
const SYSTEM_ID = '99999999-9999-4999-8999-999999999999'
const USER_ID = '33333333-3333-4333-8333-333333333333'
const PATCH_RIYADH = `PATCH /api/admin/cities/${RIYADH_ID}`
const PATCH_USER = `PATCH /api/admin/users/${USER_ID}`

const RIYADH = { id: RIYADH_ID, code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: JEDDAH_ID, code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }

function meWith(permissions: string[]) {
  return { display_name: 'مستخدم إداري (تجريبي)', cities: [], permissions }
}

const ADMIN = meWith([
  'contract:read',
  'contract:assign_city',
  'city:manage',
  'user:manage',
  'user:manage_cities',
])

const PENDING_ITEM = {
  id: CONTRACT_ID,
  contract_number: 'DOC-0001',
  page_count: 12,
  received_at: '2026-12-10',
  suggestion: { city: RIYADH, confidence: 0.82, method: 'label_anchor' },
  number_reading: { value: 'SYN-1001', page: 3, confidence: 0.9 },
}

const ADMIN_CITY_LIST = {
  items: [
    { ...RIYADH, is_system: false, is_active: true, variants: ['رياض'] },
    { ...JEDDAH, is_system: false, is_active: false, variants: [] },
    {
      id: SYSTEM_ID,
      code: 'UNASSIGNED',
      name: 'Unassigned',
      name_ar: 'غير مسندة',
      is_system: true,
      is_active: true,
      variants: [],
    },
  ],
}

const USER = {
  id: USER_ID,
  display_name: 'قارئ تجريبي',
  is_active: true,
  cities: [RIYADH],
  roles: ['city_reader'],
}

function userRoutesFor(): Routes {
  return routesFor(ADMIN, {
    [USERS]: json({ items: [USER] }),
    [CITIES]: json({ items: [RIYADH, JEDDAH] }),
  })
}

const ERROR_BODY = { error: { code: 'x', message: 'neutral', request_id: 'req-1' } }

function routesFor(me: unknown, extra: Routes = {}): Routes {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(me), ...extra }
}

/** Answers in turn; the last answer repeats. */
function sequence(...handlers: Handler[]): Handler {
  let index = 0
  return (init) => {
    const handler = handlers[Math.min(index, handlers.length - 1)]
    index += 1
    if (handler === undefined) {
      throw new Error('no handler')
    }
    return handler(init)
  }
}

function bodyOf(fetchMock: ReturnType<typeof stubApi>, key: string): unknown {
  const call = fetchMock.mock.calls.find(
    ([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === key,
  )
  const body = call?.[1]?.body
  return typeof body === 'string' ? (JSON.parse(body) as unknown) : undefined
}

function rowOf(target: string | HTMLElement): HTMLElement {
  const element = typeof target === 'string' ? screen.getByText(target) : target
  const row = element.closest('tr')
  if (row === null) {
    throw new Error('no table row for the given element')
  }
  return row
}

function open(path: string) {
  window.history.replaceState(null, '', path)
  render(<App />)
}

beforeEach(() => {
  window.history.replaceState(null, '', '/admin')
  // jsdom has no object URLs; the terms step shows a page picture.
  stubObjectUrls()
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
})

describe('admin menu (presentation only; the server is the gate)', () => {
  it('shows every tab to a user with every admin permission', async () => {
    stubApi(
      routesFor(ADMIN, {
        [PENDING]: json({ items: [], next_cursor: null }),
        [CITIES]: json({ items: [] }),
      }),
    )
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).getByRole('link', { name: 'الإدارة' })).toHaveAttribute('href', '/admin')
    expect(
      await screen.findByRole('heading', { name: 'العقود بانتظار تأكيد المدينة' }),
    ).toBeInTheDocument()
    const tabs = screen.getByRole('navigation', { name: 'أقسام الإدارة' })
    for (const name of ['العقود بانتظار المدينة', 'بحاجة إلى متابعة', 'المدن', 'المستخدمون']) {
      expect(within(tabs).getByRole('link', { name })).toBeInTheDocument()
    }
  })

  it('shows no admin menu or screen without an admin permission, and calls no admin route', async () => {
    const fetchMock = stubApi(routesFor(meWith(['contract:read'])))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).queryByRole('link', { name: 'الإدارة' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call.includes('/admin'))).toEqual([])
  })

  it('shows only the tabs the permissions cover', async () => {
    stubApi(routesFor(meWith(['contract:read', 'city:manage'])))
    open('/admin/users')

    const tabs = await screen.findByRole('navigation', { name: 'أقسام الإدارة' })
    expect(within(tabs).getByRole('link', { name: 'المدن' })).toBeInTheDocument()
    expect(within(tabs).queryByRole('link', { name: 'المستخدمون' })).not.toBeInTheDocument()
    expect(within(tabs).queryByRole('link', { name: 'بحاجة إلى متابعة' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
  })
})

describe('pending confirmation queue', () => {
  function pendingRoutes(extra: Routes = {}): Routes {
    return routesFor(ADMIN, {
      [PENDING]: json({ items: [PENDING_ITEM], next_cursor: null }),
      [CITIES]: json({ items: [RIYADH, JEDDAH] }),
      [PENDING_TERMS_GET]: json(PENDING_TERMS),
      [PAGE_IMAGE(1)]: png(),
      [PAGE_IMAGE(2)]: png(),
      ...extra,
    })
  }

  /** Step 1 (city, number), then, unless refused before any request, step 2 (the terms). */
  async function confirmWith(number: string, withTerms = true) {
    const row = rowOf(await screen.findByText('DOC-0001'))
    fireEvent.change(within(row).getByLabelText('رقم العقد'), { target: { value: number } })
    fireEvent.change(within(row).getByLabelText('المدينة'), { target: { value: JEDDAH_ID } })
    fireEvent.click(within(row).getByRole('button', { name: 'متابعة إلى الشروط' }))
    if (withTerms) {
      fireEvent.click(await screen.findByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    }
    return row
  }

  it('the first confirmation sends the showroom name from the file name suggestion (P-22)', async () => {
    const fetchMock = stubApi(
      pendingRoutes({
        [PENDING_TERMS_GET]: json({ ...PENDING_TERMS, showroom: { name: null, suggested: 'معرض تجريبي' } }),
        [CONFIRM]: empty(204),
      }),
    )
    open('/admin/pending')
    const row = rowOf(await screen.findByText('DOC-0001'))
    fireEvent.change(within(row).getByLabelText('المدينة'), { target: { value: JEDDAH_ID } })
    fireEvent.click(within(row).getByRole('button', { name: 'متابعة إلى الشروط' }))
    const field = await screen.findByLabelText('اسم المعرض')
    expect(field).toHaveValue('معرض تجريبي')
    expect(field).toHaveAccessibleDescription(/مقترح من اسم الملف/)
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    await screen.findByText(/تم تأكيد العقد DOC-0001/)
    expect(bodyOf(fetchMock, CONFIRM)).toEqual({
      city_id: JEDDAH_ID,
      contract_number: 'SYN-1001',
      terms: { ...SENT_TERMS.terms, showroom_name: 'معرض تجريبي' },
      terms_version: TERMS_VERSION,
    })
  })

  it('lists the suggestion, the extracted number with its page, and no sample badge', async () => {
    stubApi(pendingRoutes())
    open('/admin/pending')

    const row = rowOf(await screen.findByText('DOC-0001'))
    expect(row).toHaveTextContent('الرياض')
    expect(row).toHaveTextContent('٨٢٪')
    expect(row).toHaveTextContent('SYN-1001')
    expect(row).toHaveTextContent('صفحة ٣')
    expect(row).toHaveTextContent('١٠ ديسمبر ٢٠٢٦')
    // Pre-filled from the suggestion and the number reading, never from the provisional number.
    expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
    expect(within(row).getByLabelText('رقم العقد')).toHaveValue('SYN-1001')
    expect(screen.queryByText('mock')).not.toBeInTheDocument()
  })

  it('confirms city and number in one request with exactly the API fields, then refreshes', async () => {
    const fetchMock = stubApi(
      pendingRoutes({
        [PENDING]: sequence(
          json({ items: [PENDING_ITEM], next_cursor: null }),
          json({ items: [], next_cursor: null }),
        ),
        [CONFIRM]: empty(204),
      }),
    )
    open('/admin/pending')

    await confirmWith('  SYN-2002 ')
    expect(await screen.findByText(/تم تأكيد العقد DOC-0001: المدينة جدة، الرقم SYN-2002/)).toBeInTheDocument()
    expect(bodyOf(fetchMock, CONFIRM)).toEqual({ city_id: JEDDAH_ID, contract_number: 'SYN-2002', ...SENT_TERMS })
    expect(await screen.findByText('لا توجد عقود بانتظار المدينة.')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === PENDING)).toHaveLength(2)
  })

  describe('renews contract (optional, #26)', () => {
    const RENEWED = '66666666-6666-4666-8666-666666666666'

    async function confirmRenewing(renews: string, withTerms = true) {
      const row = rowOf(await screen.findByText('DOC-0001'))
      fireEvent.change(within(row).getByLabelText('يجدد عقد رقم (اختياري)'), {
        target: { value: renews },
      })
      fireEvent.click(within(row).getByRole('button', { name: 'متابعة إلى الشروط' }))
      if (withTerms) {
        fireEvent.click(await screen.findByRole('button', { name: 'تأكيد العقد مع الشروط' }))
      }
      return row
    }

    it('sends renews_contract_id when given', async () => {
      const fetchMock = stubApi(pendingRoutes({ [CONFIRM]: empty(204) }))
      open('/admin/pending')

      await confirmRenewing(` ${RENEWED} `)
      expect(await screen.findByText(/تم تأكيد العقد DOC-0001/)).toBeInTheDocument()
      expect(bodyOf(fetchMock, CONFIRM)).toEqual({
        city_id: RIYADH_ID,
        contract_number: 'SYN-1001',
        renews_contract_id: RENEWED,
        ...SENT_TERMS,
      })
    })

    it('omits the field when empty', async () => {
      const fetchMock = stubApi(pendingRoutes({ [CONFIRM]: empty(204) }))
      open('/admin/pending')

      await confirmRenewing('')
      expect(await screen.findByText(/تم تأكيد العقد DOC-0001/)).toBeInTheDocument()
      expect(bodyOf(fetchMock, CONFIRM)).toEqual({ city_id: RIYADH_ID, contract_number: 'SYN-1001', ...SENT_TERMS })
    })

    it('refuses a malformed ID without calling the server', async () => {
      const fetchMock = stubApi(pendingRoutes())
      open('/admin/pending')

      const row = await confirmRenewing('not-an-id', false)
      expect(await within(row).findByRole('alert')).toHaveTextContent('معرّف العقد المجدَّد غير صالح.')
      expect(calls(fetchMock)).not.toContain(CONFIRM)
    })

    it.each([
      [404, 'العقد المجدَّد غير موجود أو خارج صلاحيتك'],
      [409, 'أو العقد المجدَّد مرتبط بتجديد آخر، أو تغيّرت شروط العقد منذ فتحها'],
    ])('a %i shows a neutral message without the ID', async (status, text) => {
      stubApi(pendingRoutes({ [CONFIRM]: json(ERROR_BODY, status) }))
      open('/admin/pending')

      await confirmRenewing(RENEWED)
      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent(text)
      expect(alert).not.toHaveTextContent(RENEWED)
    })
  })

  it('loads the terms for the contract, prefills them, and shows the picture of the first reading\'s page', async () => {
    const fetchMock = stubApi(pendingRoutes())
    open('/admin/pending')
    await confirmWith('SYN-2002', false)
    expect(await screen.findByLabelText('تاريخ البداية (ميلادي)')).toHaveValue('2025-01-01')
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveValue('48000')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })).toBeInTheDocument()
    expect(panel).toHaveTextContent('الصفحة ١ من ١٢')
    expect(calls(fetchMock).filter((call) => call.includes('/pages/'))).toEqual([PAGE_IMAGE(1)])
    expect(calls(fetchMock)).toContain(PENDING_TERMS_GET)
    expect(calls(fetchMock)).not.toContain(CONFIRM)
  })

  it('«الصفحة التالية» stops at the last page of the document', async () => {
    stubApi(pendingRoutes({ [PENDING]: json({ items: [{ ...PENDING_ITEM, page_count: 2 }], next_cursor: null }) }))
    open('/admin/pending')
    await confirmWith('SYN-2002', false)
    const panel = await screen.findByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    await within(panel).findByRole('img', { name: 'صورة الصفحة ٢ من العقد' })
    expect(within(panel).getByRole('button', { name: 'الصفحة التالية' })).toBeDisabled()
  })

  it('409 no_page_images says the pages are not ready, reloads nothing and resends nothing', async () => {
    const fetchMock = stubApi(
      pendingRoutes({
        [CONFIRM]: json({ error: { code: 'no_page_images', message: 'x', request_id: 'r3' } }, 409),
      }),
    )
    open('/admin/pending')
    await confirmWith('SYN-2002')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('صور صفحات هذا العقد غير جاهزة بعد')
    expect(alert).not.toHaveTextContent('أُعيد تحميل الشروط')
    expect(calls(fetchMock).filter((call) => call === PENDING_TERMS_GET)).toHaveLength(1)
    expect(calls(fetchMock).filter((call) => call === CONFIRM)).toHaveLength(1)
  })

  it('never confirms without the terms: no terms permission, no confirmation', async () => {
    const fetchMock = stubApi(pendingRoutes({ [PENDING_TERMS_GET]: json(ERROR_BODY, 403) }))
    open('/admin/pending')
    await confirmWith('SYN-2002', false)
    expect(await screen.findByRole('alert')).toHaveTextContent('لا يُؤكَّد العقد من هنا دون شروطه')
    expect(screen.queryByRole('button', { name: 'تأكيد العقد مع الشروط' })).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CONFIRM)
  })

  it('an empty rent is refused before any request until it is a value or «غير مذكور في العقد»', async () => {
    const fetchMock = stubApi(pendingRoutes({ [CONFIRM]: empty(204) }))
    open('/admin/pending')
    await confirmWith('SYN-2002', false)
    fireEvent.change(await screen.findByLabelText('الأجرة السنوية (ريال)'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    expect(await screen.findByText(/أدخل الأجرة السنوية/)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CONFIRM)
    fireEvent.click(screen.getByLabelText('الأجرة السنوية غير مذكور في العقد'))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    expect(await screen.findByText(/تم تأكيد العقد DOC-0001/)).toBeInTheDocument()
    expect(bodyOf(fetchMock, CONFIRM)).toMatchObject({
      terms: { annual_rent: null, rent_not_stated: true },
      terms_version: TERMS_VERSION,
    })
  })

  it('a 409 reloads the terms and their version and never resends', async () => {
    const NEW_VERSION = 'pendingversionpendingversion0002'
    let served = 0
    const fetchMock = stubApi(
      pendingRoutes({
        [PENDING_TERMS_GET]: () => {
          served += 1
          return jsonResponse(served === 1 ? PENDING_TERMS : { ...PENDING_TERMS, version: NEW_VERSION })
        },
        [CONFIRM]: json(ERROR_BODY, 409),
      }),
    )
    open('/admin/pending')
    await confirmWith('SYN-2002')
    expect(await screen.findByRole('alert')).toHaveTextContent('أُعيد تحميل الشروط')
    await vi.waitFor(() => {
      expect(served).toBe(2)
    })
    expect(calls(fetchMock).filter((call) => call === CONFIRM)).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    await vi.waitFor(() => {
      expect(calls(fetchMock).filter((call) => call === CONFIRM)).toHaveLength(2)
    })
    const versions = fetchMock.mock.calls
      .filter(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === CONFIRM)
      .map(([, init]) => (JSON.parse(init?.body as string) as { terms_version: string }).terms_version)
    expect(versions).toEqual([TERMS_VERSION, NEW_VERSION])
  })

  it('after a stale-terms 409 the page picture is asked for again and the list\'s page count is dropped', async () => {
    const urls = stubObjectUrls()
    const NEW_VERSION = 'pendingversionpendingversion0002'
    let served = 0
    const fetchMock = stubApi(
      pendingRoutes({
        [PENDING_TERMS_GET]: () => {
          served += 1
          return jsonResponse(served === 1 ? PENDING_TERMS : { ...PENDING_TERMS, version: NEW_VERSION })
        },
        [CONFIRM]: json(ERROR_BODY, 409),
      }),
    )
    open('/admin/pending')
    await confirmWith('SYN-2002', false)
    const before = await screen.findByRole('complementary', { name: 'صفحات العقد' })
    await within(before).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(before).toHaveTextContent('الصفحة ١ من ١٢')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('أُعيد تحميل الشروط')
    // The current document may be another one: its picture is fetched again, the picture shown
    // before is dropped, and the page count the list saw is no longer claimed.
    await vi.waitFor(() => {
      expect(calls(fetchMock).filter((call) => call === PAGE_IMAGE(1))).toHaveLength(2)
    })
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    const image = await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(image).toHaveAttribute('src', urls.made[1])
    expect(urls.revoked).toEqual([urls.made[0]])
    expect(panel).toHaveTextContent('الصفحة ١')
    expect(panel).not.toHaveTextContent('من ١٢')
    expect(within(panel).getByRole('button', { name: 'الصفحة التالية' })).toBeEnabled()
  })

  it('refuses a provisional DOC- number without calling the server', async () => {
    const fetchMock = stubApi(pendingRoutes())
    open('/admin/pending')

    await confirmWith('DOC-7', false)
    expect(await screen.findByRole('alert')).toHaveTextContent('الرقم المؤقت')
    expect(calls(fetchMock)).not.toContain(CONFIRM)
  })

  it.each([
    [409, 'تعارض: رقم العقد مستخدم لعقد آخر'],
    [422, 'رفض الخادم القيم: تحقق من المدينة والرقم والشروط.'],
    [429, 'حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.'],
    [403, 'لا تملك صلاحية تنفيذ هذا الإجراء.'],
  ])('shows a neutral message for %i without echoing the input', async (status, text) => {
    stubApi(pendingRoutes({ [CONFIRM]: json({ error: { code: 'x', message: 'SECRET-DETAIL' } }, status) }))
    open('/admin/pending')

    await confirmWith('SYN-ECHO-9')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(alert).not.toHaveTextContent('SYN-ECHO-9')
    expect(screen.queryByText(/SECRET-DETAIL/)).not.toBeInTheDocument()
  })

  it('a 422 with field codes puts each message beside its field (P-23)', async () => {
    stubApi(
      pendingRoutes({
        [CONFIRM]: json(
          {
            error: {
              code: 'validation_error',
              message: 'SECRET-DETAIL',
              details: [
                { field: 'city_id' },
                { field: 'contract_number', input: 'SECRET-INPUT' },
                { field: 'renews_contract_id' },
                { field: 'start_date', loc: ['body', 'terms', 'start_date'], type: 'date_parsing' },
              ],
            },
          },
          422,
        ),
      }),
    )
    open('/admin/pending')

    const row = await confirmWith('SYN-ECHO-9')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('رفض الخادم بعض القيم. راجع الحقول المشار إليها.')
    expect(within(row).getByLabelText('المدينة')).toHaveAccessibleDescription(/رفض الخادم المدينة/)
    expect(within(row).getByLabelText('المدينة')).toHaveAttribute('aria-invalid', 'true')
    expect(within(row).getByLabelText('رقم العقد')).toHaveAccessibleDescription(/رفض الخادم رقم العقد/)
    expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveAccessibleDescription(/رفض الخادم معرّف العقد المجدَّد/)
    expect(screen.getByLabelText('تاريخ البداية (ميلادي)')).toHaveAccessibleDescription(/رفض الخادم تاريخ البداية/)
    // Only our own texts: no input, no server message, no code.
    for (const text of screen.getAllByText(/رفض الخادم/)) {
      expect(text).not.toHaveTextContent('SYN-ECHO-9')
    }
    expect(document.body).not.toHaveTextContent(/SECRET|date_parsing|city_id|contract_number/)
  })

  it('a 422 on the first confirmation keeps what was typed while the answer was on its way (P-23)', async () => {
    let answer: (response: Response) => void = () => undefined
    stubApi(
      pendingRoutes({
        [CONFIRM]: () =>
          new Promise<Response>((resolve) => {
            answer = resolve
          }),
      }),
    )
    open('/admin/pending')

    await confirmWith('SYN-ECHO-9')
    // The request is on its way; the terms fields stay open and the user goes on typing.
    const rent = screen.getByLabelText('الأجرة السنوية (ريال)')
    const end = screen.getByLabelText('تاريخ النهاية (ميلادي)')
    fireEvent.change(rent, { target: { value: '51000' } })
    fireEvent.change(end, { target: { value: '2026-06-30' } })

    await act(async () => {
      answer(
        jsonResponse(
          { error: { code: 'validation_error', message: 'm', details: [{ field: 'start_date' }] } },
          422,
        ),
      )
      await Promise.resolve()
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('رفض الخادم بعض القيم. راجع الحقول المشار إليها.')
    expect(screen.getByLabelText('تاريخ البداية (ميلادي)')).toHaveAccessibleDescription(/رفض الخادم تاريخ البداية/)
    // The answer brought only the errors: nothing typed meanwhile went back to what was sent.
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveValue('51000')
    expect(screen.getByLabelText('تاريخ النهاية (ميلادي)')).toHaveValue('2026-06-30')
  })

  describe('opened from an upload (P-23)', () => {
    const UPLOAD_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
    const OTHER_ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d2f'
    const RENEWED_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'
    const UPLOAD = `GET /api/admin/uploads/${UPLOAD_ID}`
    const FROM_UPLOAD = `/admin/pending?upload=${UPLOAD_ID}`
    const upload = (change: Record<string, unknown> = {}) => ({
      id: UPLOAD_ID,
      kind: 'renewal',
      state: 'awaiting_confirmation',
      reason_code: null,
      created_at: '2026-12-27T09:00:00Z',
      uploader: { id: USER_ID, display_name: 'رافع تجريبي' },
      city: JEDDAH,
      showroom_suggested: null,
      target: { contract_id: RENEWED_ID, contract_number: 'SYN-8001', city: JEDDAH },
      contract_id: CONTRACT_ID,
      document: { version: 1, page_count: 12, has_page_images: true },
      current_version: null,
      decision: null,
      ...change,
    })
    const TWO = json({
      items: [{ ...PENDING_ITEM, id: OTHER_ID, contract_number: 'DOC-0002' }, PENDING_ITEM],
      next_cursor: null,
    })

    it('a renewal: the contract comes first, with the server’s city, target and the target’s number', async () => {
      const fetchMock = stubApi(pendingRoutes({ [PENDING]: TWO, [UPLOAD]: json(upload()), [CONFIRM]: empty(204) }))
      open(FROM_UPLOAD)

      const row = rowOf(await screen.findByText('DOC-0001'))
      expect(screen.getAllByRole('row')[1]).toBe(row)
      // The uploader's city, not the system's suggestion (Riyadh); both can still be changed.
      expect(within(row).getByLabelText('المدينة')).toHaveValue(JEDDAH_ID)
      const renews = within(row).getByLabelText(/يجدد عقد رقم/)
      expect(renews).toHaveValue(RENEWED_ID)
      // The administrator sees the NUMBER of the contract to renew, not only its ID.
      expect(renews).toHaveAccessibleDescription(/العقد الذي اختاره الرافع للتجديد: رقم SYN-8001/)
      expect(within(row).getByRole('note')).toHaveTextContent(
        'المدينة والعقد المجدَّد معبآن مما اختاره الرافع. راجع القيم قبل التأكيد.',
      )
      // The other contract keeps the system's suggestion and gets no note.
      const other = rowOf(screen.getByText('DOC-0002'))
      expect(within(other).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(other).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(within(other).queryByRole('note')).not.toBeInTheDocument()

      fireEvent.click(within(row).getByRole('button', { name: 'متابعة إلى الشروط' }))
      fireEvent.click(await screen.findByRole('button', { name: 'تأكيد العقد مع الشروط' }))
      await screen.findByText(/تم تأكيد العقد/)
      expect(bodyOf(fetchMock, CONFIRM)).toMatchObject({ city_id: JEDDAH_ID, renews_contract_id: RENEWED_ID })
      // Decided: the address no longer names the upload, and it was read once.
      expect(window.location.search).toBe('')
      expect(calls(fetchMock).filter((call) => call === UPLOAD)).toHaveLength(1)
    })

    it('the number leaves when the administrator changes the renewed contract', async () => {
      stubApi(pendingRoutes({ [UPLOAD]: json(upload()) }))
      open(FROM_UPLOAD)

      const row = rowOf(await screen.findByText('DOC-0001'))
      const renews = within(row).getByLabelText(/يجدد عقد رقم/)
      fireEvent.change(renews, { target: { value: OTHER_ID } })
      expect(within(row).queryByText(/العقد الذي اختاره الرافع للتجديد/)).not.toBeInTheDocument()
      fireEvent.change(within(row).getByLabelText('المدينة'), { target: { value: RIYADH_ID } })
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
    })

    it('a new contract fills the city only', async () => {
      stubApi(pendingRoutes({ [UPLOAD]: json(upload({ kind: 'new', target: null })) }))
      open(FROM_UPLOAD)

      const row = rowOf(await screen.findByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(JEDDAH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(within(row).getByRole('note')).toHaveTextContent('المدينة معبأة مما اختاره الرافع.')
    })

    it('a city outside the list of cities is not filled', async () => {
      const outside = { id: SYSTEM_ID, code: 'OTHER', name: 'Other', name_ar: 'مدينة أخرى' }
      stubApi(pendingRoutes({ [UPLOAD]: json(upload({ kind: 'new', target: null, city: outside })) }))
      open(FROM_UPLOAD)

      const row = rowOf(await screen.findByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(row).getByRole('note')).toHaveTextContent('لم يُعبأ شيء مما اختاره الرافع.')
    })

    it.each<[string, Handler, string]>([
      ['a 404', json({ error: { code: 'not_found', message: 'SECRET-DETAIL' } }, 404), 'الملف المرفوع غير موجود أو لم يعد متاحًا. لم يُعبأ شيء منه.'],
      ['an upload already decided', json(upload({ state: 'confirmed' })), 'هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.'],
      ['a rejected upload', json(upload({ state: 'rejected', reason_code: 'rejected_by_admin' })), 'هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.'],
      ['a version', json(upload({ kind: 'version', current_version: 1 })), 'هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.'],
      ['an upload not loaded yet', json(upload({ contract_id: null, document: null })), 'هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.'],
      ['a 500', json({ error: { code: 'x' } }, 500), 'تعذّرت قراءة الملف المرفوع. لم يُعبأ شيء منه'],
    ])('%s: a plain message and nothing prefilled', async (_name, handler, text) => {
      stubApi(pendingRoutes({ [UPLOAD]: handler }))
      open(FROM_UPLOAD)

      const row = rowOf(await screen.findByText('DOC-0001'))
      expect(screen.getByText(text, { exact: false })).toBeInTheDocument()
      // The system's suggestion, as without an upload; no claim about the uploader.
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(within(row).queryByRole('note')).not.toBeInTheDocument()
      expect(document.body).not.toHaveTextContent(/مما اختاره الرافع|SECRET-DETAIL/)
    })

    it('an address cannot claim what the uploader chose: the old parameters and a bad ID fill nothing', async () => {
      const fetchMock = stubApi(pendingRoutes())
      open(`/admin/pending?contract=${CONTRACT_ID}&city=${JEDDAH_ID}&renews=${RENEWED_ID}`)

      let row = rowOf(await screen.findByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(document.body).not.toHaveTextContent(/مما اختاره الرافع/)
      cleanup()

      // Not a UUID: no request at all, and the plain message.
      open('/admin/pending?upload=../x')
      row = rowOf(await screen.findByText('DOC-0001'))
      expect(screen.getByText('الملف المرفوع غير موجود أو لم يعد متاحًا. لم يُعبأ شيء منه.')).toBeInTheDocument()
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(calls(fetchMock).some((call) => call.includes('/api/admin/uploads'))).toBe(false)
    })

    it('coming back to the same upload asks again and keeps nothing of the earlier answer', async () => {
      const fetchMock = stubApi(
        pendingRoutes({
          [UPLOAD]: sequence(json(upload()), json(upload({ state: 'rejected', reason_code: 'rejected_by_admin' }))),
        }),
      )
      open(FROM_UPLOAD)
      let row = rowOf(await screen.findByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(JEDDAH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue(RENEWED_ID)

      // The tab's own link names no upload: the row starts over, without the uploader's values.
      fireEvent.click(screen.getByRole('link', { name: 'العقود بانتظار المدينة' }))
      await waitFor(() => {
        expect(window.location.search).toBe('')
      })
      row = rowOf(await screen.findByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(document.body).not.toHaveTextContent(/مما اختاره الرافع/)

      // Back to the same address: the upload is read again; it no longer waits.
      act(() => {
        window.history.back()
      })
      expect(await screen.findByText('هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.')).toBeInTheDocument()
      row = rowOf(screen.getByText('DOC-0001'))
      expect(within(row).getByLabelText('المدينة')).toHaveValue(RIYADH_ID)
      expect(within(row).getByLabelText(/يجدد عقد رقم/)).toHaveValue('')
      expect(document.body).not.toHaveTextContent(/مما اختاره الرافع/)
      expect(calls(fetchMock).filter((call) => call === UPLOAD)).toHaveLength(2)
    })

    it('says so when the contract of the upload is not among the shown ones', async () => {
      stubApi(pendingRoutes({ [UPLOAD]: json(upload({ contract_id: OTHER_ID })) }))
      open(FROM_UPLOAD)

      await screen.findByText('DOC-0001')
      expect(
        screen.getByText(/العقد الذي فتحته من الملفات المرفوعة ليس ضمن المعروض هنا: لم يعد بانتظار التأكيد\./),
      ).toBeInTheDocument()
    })
  })

  it.each([
    ['version', 'version'],
    ['a code outside the list', 'something_new'],
    ['reason, which this form does not have', 'reason'],
  ])('a 422 naming %s keeps the general message', async (_name, field) => {
    stubApi(pendingRoutes({ [CONFIRM]: json({ error: { code: 'validation_error', details: [{ field }] } }, 422) }))
    open('/admin/pending')

    await confirmWith('SYN-2002')
    expect(await screen.findByRole('alert')).toHaveTextContent('رفض الخادم القيم: تحقق من المدينة والرقم والشروط.')
    expect(document.body).not.toHaveTextContent(field)
  })

  it('a 404 on confirm says the contract no longer waits and refreshes the list', async () => {
    const fetchMock = stubApi(
      pendingRoutes({
        [PENDING]: sequence(
          json({ items: [PENDING_ITEM], next_cursor: null }),
          json({ items: [], next_cursor: null }),
        ),
        [CONFIRM]: json(ERROR_BODY, 404),
      }),
    )
    open('/admin/pending')

    await confirmWith('SYN-2002')
    expect(await screen.findByText('لا توجد عقود بانتظار المدينة.')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === PENDING)).toHaveLength(2)
  })

  it('a 401 while listing returns to the login screen', async () => {
    stubApi(
      pendingRoutes({
        [PENDING]: json({}, 401),
        [DEV_USERS]: json({ users: [] }),
      }),
    )
    open('/admin/pending')

    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })

  it.each([403, 404])('a %i while listing shows the neutral refusal', async (status) => {
    stubApi(pendingRoutes({ [PENDING]: json(ERROR_BODY, status) }))
    open('/admin/pending')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'لا تملك صلاحية عرض قائمة العقود بانتظار المدينة.',
    )
  })

  it('a 429 while listing asks to wait; a 500 shows the request ID only', async () => {
    stubApi(pendingRoutes({ [PENDING]: json(ERROR_BODY, 429) }))
    open('/admin/pending')
    expect(await screen.findByRole('alert')).toHaveTextContent('انتظر قليلًا')
    cleanup()

    stubApi(pendingRoutes({ [PENDING]: json(ERROR_BODY, 500) }))
    open('/admin/pending')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('req-1')
    expect(alert).not.toHaveTextContent('neutral')
  })

  it('loads the next page with the opaque cursor', async () => {
    const second = { ...PENDING_ITEM, id: '44444444-4444-4444-8444-444444444444', contract_number: 'DOC-0002' }
    stubApi(
      pendingRoutes({
        [PENDING]: json({ items: [PENDING_ITEM], next_cursor: 'abc_1=' }),
        'GET /api/admin/pending?limit=20&cursor=abc_1%3D': json({ items: [second], next_cursor: null }),
      }),
    )
    open('/admin/pending')

    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    expect(await screen.findByText('DOC-0002')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
  })
})

describe('needs attention', () => {
  const ITEM = {
    contract_id: CONTRACT_ID,
    contract_number: 'SYN-4001',
    city: RIYADH,
    version: 2,
    reason: 'no_searchable_text',
    since: '2026-12-12T08:00:00Z',
  }

  it('lists versions with a readable reason and a link to the contract', async () => {
    stubApi(
      routesFor(ADMIN, {
        [ATTENTION]: json({
          items: [
            ITEM,
            { ...ITEM, version: 3, reason: 'OcrError' },
            { ...ITEM, version: 4, reason: 'failed: /srv/store/x.pdf' },
            { ...ITEM, version: 5, reason: 'a1_page_image_too_large' },
          ],
          next_cursor: null,
        }),
      }),
    )
    open('/admin/attention')

    const table = await screen.findByRole('table', { name: 'نسخ بحاجة إلى متابعة' })
    expect(table).toHaveTextContent('لا يوجد نص قابل للبحث')
    expect(table).toHaveTextContent('فشلت المعالجة OcrError')
    // A page picture over the size cap: what happened and what to do, not the code.
    expect(table).toHaveTextContent('صورة إحدى الصفحات أكبر من الحد المسموح حتى بعد تصغيرها')
    expect(table).toHaveTextContent(
      'يحتاج المستند إلى نسخة جديدة ممسوحة ضوئيًا بدقة أقل أو بحجم صفحة أصغر؛ تواصل مع مسؤول النظام لإدخالها.',
    )
    // No upload exists in the application yet: the text must not send the user to one.
    expect(table).not.toHaveTextContent('ارفع')
    expect(table).not.toHaveTextContent('a1_page_image_too_large')
    // A reason that is not a plain code is not shown.
    expect(table).not.toHaveTextContent('/srv/store')
    expect(table).toHaveTextContent('١٢ ديسمبر ٢٠٢٦')
    expect(within(table).getAllByRole('link', { name: 'SYN-4001' })[0]).toHaveAttribute(
      'href',
      `/contracts/${CONTRACT_ID}`,
    )
  })

  it.each([403, 404])('a %i shows the neutral refusal', async (status) => {
    stubApi(routesFor(ADMIN, { [ATTENTION]: json(ERROR_BODY, status) }))
    open('/admin/attention')
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية')
  })

  it('a 401 returns to the login screen', async () => {
    stubApi(routesFor(ADMIN, { [ATTENTION]: json({}, 401), [DEV_USERS]: json({ users: [] }) }))
    open('/admin/attention')
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })
})

describe('cities', () => {
  function cityRoutes(extra: Routes = {}): Routes {
    return routesFor(ADMIN, { [ADMIN_CITIES]: json(ADMIN_CITY_LIST), ...extra })
  }

  it('lists cities, marks inactive ones, and keeps the system city read-only', async () => {
    stubApi(cityRoutes())
    open('/admin/cities')

    const table = await screen.findByRole('table', { name: 'قائمة المدن وأسماؤها البديلة' })
    expect(rowOf(within(table).getByText('جدة'))).toHaveTextContent('لا تُسند إليها عقود جديدة')
    const system = rowOf(within(table).getByText('UNASSIGNED'))
    expect(system).toHaveTextContent('للقراءة فقط')
    expect(within(system).queryByRole('button')).not.toBeInTheDocument()
    expect(within(table).getByRole('list', { name: 'أسماء بديلة لمدينة الرياض' })).toHaveTextContent('رياض')
  })

  it('creates a city with exactly code, name, and name_ar, then refreshes', async () => {
    const created = { id: '55555555-5555-4555-8555-555555555555', code: 'ABHA', name: 'Abha', name_ar: 'أبها', is_system: false, is_active: true, variants: [] }
    const fetchMock = stubApi(cityRoutes({ 'POST /api/admin/cities': json(created, 201) }))
    open('/admin/cities')

    const form = await screen.findByRole('form', { name: 'إضافة مدينة' })
    fireEvent.change(within(form).getByLabelText('الرمز'), { target: { value: 'ABHA' } })
    fireEvent.change(within(form).getByLabelText('الاسم بالعربية'), { target: { value: ' أبها ' } })
    fireEvent.change(within(form).getByLabelText('الاسم بالإنجليزية'), { target: { value: 'Abha' } })
    fireEvent.click(within(form).getByRole('button', { name: 'إضافة المدينة' }))

    expect(await screen.findByText('أُضيفت مدينة أبها.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, 'POST /api/admin/cities')).toEqual({ code: 'ABHA', name: 'Abha', name_ar: 'أبها' })
    // The reload starts after the notice is shown (the port is loaded first): wait for it.
    await vi.waitFor(() => {
      expect(calls(fetchMock).filter((call) => call === ADMIN_CITIES)).toHaveLength(2)
    })
  })

  it('a duplicate city (409) shows a neutral message', async () => {
    stubApi(cityRoutes({ 'POST /api/admin/cities': json(ERROR_BODY, 409) }))
    open('/admin/cities')

    const form = await screen.findByRole('form', { name: 'إضافة مدينة' })
    fireEvent.change(within(form).getByLabelText('الرمز'), { target: { value: 'RIYADH' } })
    fireEvent.change(within(form).getByLabelText('الاسم بالعربية'), { target: { value: 'الرياض' } })
    fireEvent.change(within(form).getByLabelText('الاسم بالإنجليزية'), { target: { value: 'Riyadh' } })
    fireEvent.click(within(form).getByRole('button', { name: 'إضافة المدينة' }))

    expect(await within(form).findByRole('alert')).toHaveTextContent('يوجد بالفعل مدينة أو اسم بديل بهذه القيمة.')
  })

  it('deactivating asks first; cancel sends nothing; confirm sends {is_active: false}', async () => {
    const fetchMock = stubApi(
      cityRoutes({ [PATCH_RIYADH]: json({ ...ADMIN_CITY_LIST.items[0], is_active: false }) }),
    )
    open('/admin/cities')

    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف مدينة الرياض' }))
    const dialog = screen.getByRole('alertdialog')
    expect(dialog).toHaveTextContent('لن تُسند إليها عقود جديدة')
    expect(within(dialog).getByRole('button', { name: 'تأكيد الإيقاف' })).toHaveFocus()
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(PATCH_RIYADH)

    fireEvent.click(screen.getByRole('button', { name: 'إيقاف مدينة الرياض' }))
    // Focus when the message first enters the DOM: a MutationObserver callback runs right after
    // that commit, before any passive effect. Focus must already be on the message there (it is
    // moved in the same commit), never on <body> for a while.
    const focusAtInsert: (Element | null)[] = []
    const observer = new MutationObserver(() => {
      if (screen.queryByText('أُوقفت مدينة الرياض.') !== null && focusAtInsert.length === 0) {
        focusAtInsert.push(document.activeElement)
      }
    })
    observer.observe(document.body, { childList: true, subtree: true })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الإيقاف' }))
    const notice = await screen.findByText('أُوقفت مدينة الرياض.')
    observer.disconnect()
    expect(bodyOf(fetchMock, PATCH_RIYADH)).toEqual({ is_active: false })
    // The row is rebuilt by the reload: focus goes to the outcome message, not to the page.
    expect(focusAtInsert).toEqual([notice])
    expect(notice).toHaveFocus()
  })

  it('the confirmation step keeps focus inside and returns it to its button on cancel', async () => {
    stubApi(cityRoutes())
    open('/admin/cities')

    const off = await screen.findByRole('button', { name: 'إيقاف مدينة الرياض' })
    fireEvent.click(off)
    // Focus moves in effects after the render: each step awaits it instead of assuming it is
    // synchronous (a CI run once saw the old focus).
    const dialog = await screen.findByRole('alertdialog')
    const confirm = within(dialog).getByRole('button', { name: 'تأكيد الإيقاف' })
    const cancel = within(dialog).getByRole('button', { name: 'إلغاء' })
    await vi.waitFor(() => {
      expect(confirm).toHaveFocus()
    })
    cancel.focus()
    fireEvent.keyDown(cancel, { key: 'Tab' })
    await vi.waitFor(() => {
      expect(confirm).toHaveFocus()
    })
    fireEvent.keyDown(confirm, { key: 'Tab', shiftKey: true })
    await vi.waitFor(() => {
      expect(cancel).toHaveFocus()
    })

    fireEvent.keyDown(dialog, { key: 'Escape' })
    await vi.waitFor(() => {
      expect(screen.getByRole('button', { name: 'إيقاف مدينة الرياض' })).toHaveFocus()
    })
  })

  it('cancelling an edit form returns focus to the button that opened it', async () => {
    stubApi(userRoutesFor())
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' }))
    fireEvent.click(screen.getByRole('button', { name: 'إلغاء' }))
    expect(screen.getByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' })).toHaveFocus()
  })

  it('activates an inactive city without a confirmation step', async () => {
    const patch = `PATCH /api/admin/cities/${JEDDAH_ID}`
    const fetchMock = stubApi(cityRoutes({ [patch]: json({ ...ADMIN_CITY_LIST.items[1], is_active: true }) }))
    open('/admin/cities')

    fireEvent.click(await screen.findByRole('button', { name: 'تفعيل مدينة جدة' }))
    expect(await screen.findByText('فُعّلت مدينة جدة.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, patch)).toEqual({ is_active: true })
  })

  it('adds a variant with only add_variants and renames with only the changed name', async () => {
    const fetchMock = stubApi(cityRoutes({ [PATCH_RIYADH]: json(ADMIN_CITY_LIST.items[0]) }))
    open('/admin/cities')

    fireEvent.click(await screen.findByRole('button', { name: 'إضافة اسم بديل لمدينة الرياض' }))
    fireEvent.change(screen.getByLabelText('اسم بديل'), { target: { value: 'الرياض العاصمة' } })
    fireEvent.click(screen.getByRole('button', { name: 'إضافة' }))
    expect(await screen.findByText('أُضيف اسم بديل لمدينة الرياض.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_RIYADH)).toEqual({ add_variants: ['الرياض العاصمة'] })

    fetchMock.mockClear()
    fireEvent.click(await screen.findByRole('button', { name: 'تعديل الاسم لمدينة الرياض' }))
    fireEvent.change(screen.getByLabelText('الاسم بالإنجليزية', { selector: 'td input' }), {
      target: { value: 'Ar Riyadh' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText('حُدّث اسم مدينة الرياض.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_RIYADH)).toEqual({ name: 'Ar Riyadh' })
  })

  it('a cancelled rename draft is not sent with a later rename', async () => {
    const fetchMock = stubApi(cityRoutes({ [PATCH_RIYADH]: json(ADMIN_CITY_LIST.items[0]) }))
    open('/admin/cities')

    fireEvent.click(await screen.findByRole('button', { name: 'تعديل الاسم لمدينة الرياض' }))
    fireEvent.change(screen.getByLabelText('الاسم بالعربية', { selector: 'td input' }), {
      target: { value: 'مسودة ملغاة' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'إلغاء' }))
    fireEvent.click(screen.getByRole('button', { name: 'تعديل الاسم لمدينة الرياض' }))
    expect(screen.getByLabelText('الاسم بالعربية', { selector: 'td input' })).toHaveValue('الرياض')
    fireEvent.change(screen.getByLabelText('الاسم بالإنجليزية', { selector: 'td input' }), {
      target: { value: 'Ar Riyadh' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText('حُدّث اسم مدينة الرياض.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_RIYADH)).toEqual({ name: 'Ar Riyadh' })
  })

  it('a stale page answer after a refresh leaves the newer request busy and the list intact', async () => {
    const held: Record<string, (body: unknown) => void> = {}
    const hold = (key: string) => () =>
      new Promise<Response>((resolve) => {
        held[key] = (body) => {
          resolve(jsonResponse(body))
        }
      })
    const fresh = { ...PENDING_ITEM, id: '77777777-7777-4777-8777-777777777777', contract_number: 'DOC-0003' }
    stubApi(
      routesFor(ADMIN, {
        [PENDING]: sequence(
          json({ items: [PENDING_ITEM], next_cursor: 'old' }),
          json({ items: [fresh], next_cursor: 'new' }),
        ),
        [CITIES]: json({ items: [RIYADH] }),
        [CONFIRM]: empty(204),
        [PENDING_TERMS_GET]: json(PENDING_TERMS),
        'GET /api/admin/pending?limit=20&cursor=old': hold('old'),
        'GET /api/admin/pending?limit=20&cursor=new': hold('new'),
      }),
    )
    open('/admin/pending')

    // Page load 1 is in flight; a confirmation refreshes the queue meanwhile.
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    const row = rowOf(screen.getByText('DOC-0001'))
    fireEvent.click(within(row).getByRole('button', { name: 'متابعة إلى الشروط' }))
    fireEvent.click(await screen.findByRole('button', { name: 'تأكيد العقد مع الشروط' }))
    expect(await screen.findByText('DOC-0003')).toBeInTheDocument()

    // Page load 2 starts; the stale answer of page load 1 arrives last.
    const more = screen.getByRole('button', { name: 'عرض المزيد' })
    fireEvent.click(more)
    expect(more).toBeDisabled()
    const staleItem = { ...PENDING_ITEM, id: '88888888-8888-4888-8888-888888888888', contract_number: 'DOC-STALE' }
    held['old']?.({ items: [staleItem], next_cursor: null })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(more).toBeDisabled()
    expect(screen.queryByText('DOC-STALE')).not.toBeInTheDocument()

    const newer = { ...PENDING_ITEM, id: '99999999-9999-4999-8999-999999999990', contract_number: 'DOC-0004' }
    held['new']?.({ items: [newer], next_cursor: null })
    expect(await screen.findByText('DOC-0004')).toBeInTheDocument()
    expect(screen.getByText('DOC-0003')).toBeInTheDocument()
    expect(screen.queryByText('DOC-STALE')).not.toBeInTheDocument()
  })

  it('a second click on "show more" while a page loads sends no second request', async () => {
    let release: (() => void) | undefined
    const fetchMock = stubApi(
      routesFor(ADMIN, {
        [PENDING]: json({ items: [PENDING_ITEM], next_cursor: 'c1' }),
        [CITIES]: json({ items: [RIYADH] }),
        'GET /api/admin/pending?limit=20&cursor=c1': () =>
          new Promise<Response>((resolve) => {
            release = () => {
              resolve(jsonResponse({ items: [], next_cursor: null }))
            }
          }),
      }),
    )
    open('/admin/pending')

    const more = await screen.findByRole('button', { name: 'عرض المزيد' })
    fireEvent.click(more)
    fireEvent.click(more)
    expect(more).toBeDisabled()
    release?.()
    await screen.findByText('DOC-0001')
    expect(calls(fetchMock).filter((call) => call.includes('cursor=c1'))).toHaveLength(1)
  })

  it.each([
    [422, 'إحدى القيم غير صالحة.'],
    [404, 'المدينة غير موجودة أو لا يمكن تعديلها.'],
    [429, 'انتظر قليلًا'],
  ])('a %i on a change shows a field message without the input', async (status, text) => {
    stubApi(cityRoutes({ [PATCH_RIYADH]: json(ERROR_BODY, status) }))
    open('/admin/cities')

    fireEvent.click(await screen.findByRole('button', { name: 'إضافة اسم بديل لمدينة الرياض' }))
    fireEvent.change(screen.getByLabelText('اسم بديل'), { target: { value: 'ECHO-VARIANT' } })
    fireEvent.click(screen.getByRole('button', { name: 'إضافة' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(alert).not.toHaveTextContent('ECHO-VARIANT')
  })

  it('a 401 returns to the login screen; a 403 shows the neutral refusal', async () => {
    stubApi(routesFor(ADMIN, { [ADMIN_CITIES]: json({}, 401), [DEV_USERS]: json({ users: [] }) }))
    open('/admin/cities')
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    cleanup()

    stubApi(routesFor(ADMIN, { [ADMIN_CITIES]: json(ERROR_BODY, 403) }))
    open('/admin/cities')
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية عرض قائمة المدن.')
  })
})

describe('users', () => {
  function userRoutes(me: unknown = ADMIN, extra: Routes = {}): Routes {
    return routesFor(me, {
      [USERS]: json({ items: [USER] }),
      [CITIES]: json({ items: [RIYADH, JEDDAH] }),
      ...extra,
    })
  }

  it('lists users with cities, roles, and state', async () => {
    stubApi(userRoutes())
    open('/admin/users')

    const table = await screen.findByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
    const row = rowOf(within(table).getByText('قارئ تجريبي'))
    expect(row).toHaveTextContent('نشط')
    expect(row).toHaveTextContent('الرياض')
    expect(row).toHaveTextContent('city_reader')
  })

  it('deactivating asks first and sends only {is_active: false}', async () => {
    const fetchMock = stubApi(userRoutes(ADMIN, { [PATCH_USER]: json({ ...USER, is_active: false }) }))
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' }))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الإيقاف' }))
    expect(await screen.findByText('أُوقف قارئ تجريبي.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_USER)).toEqual({ is_active: false })
  })

  it('shows 409 last_manager clearly', async () => {
    stubApi(userRoutes(ADMIN, { [PATCH_USER]: json(ERROR_BODY, 409) }))
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' }))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الإيقاف' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'لا يمكن تنفيذ التغيير: لن يبقى أي مستخدم نشط يستطيع إدارة المستخدمين.',
    )
  })

  it('grants and removes cities by sending the full set as city_ids', async () => {
    const fetchMock = stubApi(userRoutes(ADMIN, { [PATCH_USER]: json({ ...USER, cities: [JEDDAH] }) }))
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' }))
    const group = screen.getByRole('group', { name: 'مدن قارئ تجريبي' })
    fireEvent.click(within(group).getByLabelText('الرياض'))
    fireEvent.click(within(group).getByLabelText('جدة'))
    fireEvent.click(screen.getByRole('button', { name: 'حفظ المدن' }))
    expect(await screen.findByText('حُدّثت مدن قارئ تجريبي.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_USER)).toEqual({ city_ids: [JEDDAH_ID] })
  })

  it('shows only the actions the permissions cover', async () => {
    stubApi(userRoutes(meWith(['user:manage_cities'])))
    open('/admin/users')

    expect(await screen.findByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'إيقاف قارئ تجريبي' })).not.toBeInTheDocument()
    // F-121: user:manage_cities reads GET /api/cities, so every active city can be granted.
    fireEvent.click(screen.getByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' }))
    expect(screen.getByLabelText('الرياض')).toBeChecked()
    expect(screen.getByLabelText('جدة')).not.toBeChecked()
    expect(screen.queryByText(/يمكنك إزالة مدن هذا المستخدم فقط/)).not.toBeInTheDocument()
    cleanup()

    stubApi(userRoutes(meWith(['user:manage'])))
    open('/admin/users')
    expect(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' })).not.toBeInTheDocument()
  })

  it.each([
    [403, 'رفض الخادم التغيير: لا تملك الصلاحية، أو أن الحساب حسابك أنت.'],
    [404, 'المستخدم أو إحدى المدن غير موجودة أو خارج صلاحيتك.'],
    [422, 'إحدى القيم غير صالحة.'],
    [429, 'انتظر قليلًا'],
  ])('a %i on a change shows a neutral message', async (status, text) => {
    stubApi(userRoutes(ADMIN, { [PATCH_USER]: json(ERROR_BODY, status) }))
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' }))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الإيقاف' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })

  it('the deactivation step says that every session ends now', async () => {
    stubApi(userRoutes())
    open('/admin/users')
    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' }))
    expect(screen.getByRole('alertdialog')).toHaveTextContent('تنتهي كل جلساته الآن')
  })

  it('reactivating sends only {is_active: true}, without a confirmation step', async () => {
    const inactive = { ...USER, is_active: false }
    const fetchMock = stubApi(
      routesFor(ADMIN, {
        [USERS]: json({ items: [inactive] }),
        [CITIES]: json({ items: [RIYADH, JEDDAH] }),
        [PATCH_USER]: json(USER),
      }),
    )
    open('/admin/users')
    fireEvent.click(await screen.findByRole('button', { name: 'تفعيل قارئ تجريبي' }))
    expect(await screen.findByText('فُعّل قارئ تجريبي.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PATCH_USER)).toEqual({ is_active: true })
  })

  it('searches by display name or role, on the loaded list only', async () => {
    const other = { ...USER, id: '44444444-4444-4444-8444-444444444444', display_name: 'مدير تجريبي', roles: ['admin'] }
    const fetchMock = stubApi(
      routesFor(ADMIN, { [USERS]: json({ items: [USER, other] }), [CITIES]: json({ items: [RIYADH] }) }),
    )
    open('/admin/users')
    const search = await screen.findByRole('searchbox', { name: 'بحث بالاسم أو الدور' })
    fireEvent.change(search, { target: { value: 'مدير' } })
    expect(screen.queryByText('قارئ تجريبي')).not.toBeInTheDocument()
    expect(screen.getByText('مدير تجريبي')).toBeInTheDocument()
    fireEvent.change(search, { target: { value: 'CITY_READER' } })
    expect(screen.getByText('قارئ تجريبي')).toBeInTheDocument()
    fireEvent.change(search, { target: { value: 'لا أحد' } })
    expect(screen.getByText('لا يوجد مستخدم مطابق.')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === USERS)).toHaveLength(1)
  })

  const SET_PASSWORD = `POST /api/admin/users/${USER_ID}/password`
  // Low entropy on purpose: a made-up value the secret scanner does not take for a key.
  const SECRET = 'temporary-password-for-test'

  async function openPasswordForm() {
    fireEvent.click(await screen.findByRole('button', { name: 'كلمة مرور مؤقتة للمستخدم قارئ تجريبي' }))
    expect(screen.getByText(/تنتهي كل جلسات المستخدم الآن/)).toBeInTheDocument()
  }

  it('a temporary password is shown once with a copy button, then gone after closing', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const fetchMock = stubApi(
      userRoutes(ADMIN, { [SET_PASSWORD]: json({ login_name: 'reader.one', temporary_password: SECRET }) }),
    )
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: '  Reader.One ' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))

    const dialog = await screen.findByRole('alertdialog', { name: /كلمة مرور مؤقتة لـ/ })
    expect(dialog).toHaveTextContent(SECRET)
    expect(dialog).toHaveTextContent('reader.one')
    expect(dialog).toHaveTextContent('سلّمها للمستخدم بطريقة خاصة')
    expect(bodyOf(fetchMock, SET_PASSWORD)).toEqual({ login_name: 'reader.one' })
    await vi.waitFor(() => {
      expect(within(dialog).getByRole('button', { name: 'تم التسليم، إغلاق' })).toHaveFocus()
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'نسخ كلمة المرور' }))
    expect(await within(dialog).findByText('نُسخت كلمة المرور.')).toBeInTheDocument()
    expect(writeText).toHaveBeenCalledWith(SECRET)

    fireEvent.click(within(dialog).getByRole('button', { name: 'تم التسليم، إغلاق' }))
    expect(await screen.findByText(/أُنشئت كلمة مرور مؤقتة لـ قارئ تجريبي/)).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(SECRET)
    expect(window.location.href).not.toContain(SECRET)
    for (const storage of [localStorage, sessionStorage]) {
      const values = Array.from({ length: storage.length }, (_, i) => storage.getItem(storage.key(i) ?? ''))
      expect(values.join('|')).not.toContain(SECRET)
    }
  })

  it('Escape closes the password dialog and the password is gone', async () => {
    stubApi(userRoutes(ADMIN, { [SET_PASSWORD]: json({ login_name: 'reader.one', temporary_password: SECRET }) }))
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'reader.one' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    const dialog = await screen.findByRole('alertdialog', { name: /كلمة مرور مؤقتة لـ/ })
    fireEvent.keyDown(dialog, { key: 'Escape' })
    await vi.waitFor(() => {
      expect(document.body).not.toHaveTextContent(SECRET)
    })
  })

  it('the password dialog is modal and survives a search that hides its row', async () => {
    stubApi(userRoutes(ADMIN, { [SET_PASSWORD]: json({ login_name: 'reader.one', temporary_password: SECRET }) }))
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'reader.one' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    const dialog = await screen.findByRole('alertdialog', { name: /كلمة مرور مؤقتة لـ/ })
    // Everything behind the dialog is inert (no click, no focus).
    const search = screen.getByRole('searchbox', { hidden: true })
    expect(search.closest('[inert]')).not.toBeNull()
    fireEvent.change(search, { target: { value: 'لا أحد' } })
    expect(dialog).toBeInTheDocument()
    expect(dialog).toHaveTextContent(SECRET)
  })

  it('cancel is disabled while the password request runs', async () => {
    let answer: (response: Response) => void = () => undefined
    stubApi(
      userRoutes(ADMIN, {
        [SET_PASSWORD]: () =>
          new Promise<Response>((resolve) => {
            answer = resolve
          }),
      }),
    )
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'reader.one' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    await vi.waitFor(() => {
      expect(screen.getByRole('button', { name: 'إلغاء' })).toBeDisabled()
    })
    answer(new Response(JSON.stringify({ login_name: 'reader.one', temporary_password: SECRET }), { status: 200 }))
    expect(await screen.findByRole('alertdialog', { name: /كلمة مرور مؤقتة لـ/ })).toHaveTextContent(SECRET)
  })

  it('two passwords that finish together are both shown, one after the other', async () => {
    const otherId = '44444444-4444-4444-8444-444444444444'
    const other = { ...USER, id: otherId, display_name: 'مدير تجريبي' }
    const answers: ((response: Response) => void)[] = []
    const pending = () =>
      new Promise<Response>((resolve) => {
        answers.push(resolve)
      })
    stubApi(
      routesFor(ADMIN, {
        [USERS]: json({ items: [USER, other] }),
        [CITIES]: json({ items: [RIYADH] }),
        [SET_PASSWORD]: pending,
        [`POST /api/admin/users/${otherId}/password`]: pending,
      }),
    )
    open('/admin/users')
    for (const [name, login] of [
      ['قارئ تجريبي', 'reader.one'],
      ['مدير تجريبي', 'manager.one'],
    ] as const) {
      const opener = await screen.findByRole('button', { name: `كلمة مرور مؤقتة للمستخدم ${name}` })
      const row = opener.closest('tr')
      if (row === null) throw new Error('no row')
      fireEvent.click(opener)
      fireEvent.change(within(row).getByLabelText('اسم الدخول'), { target: { value: login } })
      fireEvent.click(within(row).getByRole('button', { name: 'إنشاء كلمة المرور' }))
    }
    await vi.waitFor(() => {
      expect(answers).toHaveLength(2)
    })
    const body = (login: string, secret: string) =>
      new Response(JSON.stringify({ login_name: login, temporary_password: secret }), { status: 200 })
    answers[0]?.(body('reader.one', 'first-made-up-value'))
    answers[1]?.(body('manager.one', 'second-made-up-value'))
    const first = await screen.findByRole('alertdialog', { name: 'كلمة مرور مؤقتة لـ قارئ تجريبي' })
    expect(first).toHaveTextContent('first-made-up-value')
    fireEvent.click(screen.getByRole('button', { name: 'تم التسليم، إغلاق' }))
    const second = await screen.findByRole('alertdialog', { name: 'كلمة مرور مؤقتة لـ مدير تجريبي' })
    expect(second).toHaveTextContent('second-made-up-value')
    expect(document.body).not.toHaveTextContent('first-made-up-value')
  })

  it('an invalid login name is refused before any request', async () => {
    const fetchMock = stubApi(userRoutes())
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'اسم عربي' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('اسم الدخول غير صالح')
    expect(calls(fetchMock)).not.toContain(SET_PASSWORD)
  })

  it.each([
    [409, 'اسم الدخول مستخدم لحساب آخر.'],
    [403, 'رفض الخادم التغيير: لا تملك الصلاحية، أو أن الحساب حسابك أنت.'],
    [404, 'المستخدم غير موجود أو خارج صلاحيتك.'],
    [422, 'اسم الدخول غير صالح'],
  ])('a %i on a temporary password shows the refusal and no password', async (status, text) => {
    stubApi(userRoutes(ADMIN, { [SET_PASSWORD]: json(ERROR_BODY, status) }))
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'reader.one' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('an answer of the wrong shape shows no password', async () => {
    stubApi(userRoutes(ADMIN, { [SET_PASSWORD]: json({ login_name: 'reader.one', temporary_password: SECRET, extra: 1 }) }))
    open('/admin/users')
    await openPasswordForm()
    fireEvent.change(screen.getByLabelText('اسم الدخول'), { target: { value: 'reader.one' } })
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء كلمة المرور' }))
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(document.body).not.toHaveTextContent(SECRET)
  })

  it('without user:manage there is no temporary-password action', async () => {
    stubApi(userRoutes(meWith(['user:manage_cities'])))
    open('/admin/users')
    expect(await screen.findByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /كلمة مرور مؤقتة/ })).not.toBeInTheDocument()
  })

  it('with user:manage only, the city list is not requested and the users stay manageable', async () => {
    const fetchMock = stubApi(userRoutes(meWith(['user:manage']), { [CITIES]: json(ERROR_BODY, 403) }))
    open('/admin/users')

    expect(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CITIES)
  })

  it('a refused city list is a failed load, not a removal-only editor', async () => {
    stubApi(userRoutes(meWith(['user:manage_cities']), { [CITIES]: json(ERROR_BODY, 403) }))
    open('/admin/users')

    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'تعديل المدن للمستخدم قارئ تجريبي' })).not.toBeInTheDocument()
  })

  it('a 401 on the city list ends the session instead of falling back', async () => {
    stubApi(userRoutes(ADMIN, { [CITIES]: json({}, 401), [DEV_USERS]: json({ users: [] }) }))
    open('/admin/users')
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })

  it('a 401 on a change returns to the login screen', async () => {
    stubApi(userRoutes(ADMIN, { [PATCH_USER]: () => jsonResponse({}, 401), [DEV_USERS]: json({ users: [] }) }))
    open('/admin/users')

    fireEvent.click(await screen.findByRole('button', { name: 'إيقاف قارئ تجريبي' }))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الإيقاف' }))
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })
})

describe('admin port selection', () => {
  it('uses the development mock only with VITE_ADMIN_MOCK=1, and labels it', async () => {
    vi.stubEnv('VITE_ADMIN_MOCK', '1')
    const fetchMock = stubApi(routesFor(ADMIN))
    open('/admin/cities')

    expect(await screen.findByRole('note')).toHaveTextContent('mock')
    expect(calls(fetchMock).filter((call) => call.includes('/admin'))).toEqual([])
  })

  it('uses the real API outside development even with VITE_ADMIN_MOCK=1', async () => {
    vi.stubEnv('DEV', false)
    vi.stubEnv('VITE_ADMIN_MOCK', '1')
    const fetchMock = stubApi(routesFor(ADMIN, { [ADMIN_CITIES]: json(ADMIN_CITY_LIST) }))
    open('/admin/cities')

    expect(await screen.findByRole('table', { name: 'قائمة المدن وأسماؤها البديلة' })).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(ADMIN_CITIES)
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
})
