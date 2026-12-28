// The administrator's decision on uploads (P-23, contract:assign_city). Every value is synthetic
// (CLAUDE.md rule 15); the page pictures are four bytes.
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import { adminUploadsQuery, parseAdminUpload, parseAdminUploadDetail } from '../api/adminUploads'
import { calls, empty, json, png, stubApi, stubObjectUrls, urlOf, type Handler, type Routes } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const WAITING = 'GET /api/admin/uploads?limit=20'
const ALL = 'GET /api/admin/uploads?limit=20&state=all'

const UPLOAD_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
const SECOND_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
const THIRD_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc3'
const TARGET_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'
const WAITING_CONTRACT_ID = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1'
const RIYADH_ID = '11111111-1111-4111-8111-111111111111'
const RIYADH = { id: RIYADH_ID, code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }

const ONE = `GET /api/admin/uploads/${UPLOAD_ID}`
const ACCEPT = `POST /api/admin/uploads/${UPLOAD_ID}/accept`
const REJECT = `POST /api/admin/uploads/${UPLOAD_ID}/reject`
const IMAGE = (n: number, id = UPLOAD_ID) => `GET /api/admin/uploads/${id}/pages/${String(n)}/image`

const ADMIN = {
  display_name: 'مسؤول تجريبي',
  cities: [],
  permissions: ['contract:read', 'contract:read_all', 'contract:assign_city'],
}

const TARGET = { contract_id: TARGET_ID, contract_number: 'SYN-8001', city: RIYADH }

const item = (change: Record<string, unknown> = {}) => ({
  id: UPLOAD_ID,
  kind: 'version',
  state: 'awaiting_confirmation',
  reason_code: null,
  created_at: '2026-12-27T09:00:00Z',
  uploader: { id: '33333333-3333-4333-8333-333333333333', display_name: 'رافع تجريبي' },
  city: RIYADH,
  showroom_suggested: 'معرض تجريبي',
  target: TARGET,
  contract_id: TARGET_ID,
  document: { version: 3, page_count: 4, has_page_images: true },
  current_version: 2,
  decision: null,
  ...change,
})

const reading = (value: string, page: number) => ({ value, page, confidence: 0.9 })

const detail = (change: Record<string, unknown> = {}) => ({
  ...item(),
  readings: {
    start_date: reading('2025-01-01', 2),
    end_date: reading('2026-12-31', 2),
    annual_rent: reading('48000.00', 3),
    start_hijri: null,
    end_hijri: null,
  },
  confirmed: {
    start_date: '2025-01-01',
    end_date: '2025-12-31',
    annual_rent: 48000,
    start_hijri: null,
    end_hijri: null,
    end_not_stated: false,
    rent_not_stated: false,
  },
  showroom: { name: 'معرض الهدف', suggested: 'معرض تجريبي' },
  ...change,
})

const list = (items: unknown[], next: string | null = null): Handler => json({ items, next_cursor: next })

function routes(extra: Routes = {}, me: unknown = ADMIN): Routes {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json(me),
    [WAITING]: list([item()]),
    [ONE]: json(detail()),
    [IMAGE(1)]: png(),
    [IMAGE(2)]: png(),
    [IMAGE(3)]: png(),
    ...extra,
  }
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

function bodiesOf(fetchMock: ReturnType<typeof stubApi>, key: string): unknown[] {
  return fetchMock.mock.calls
    .filter(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === key)
    .map(([, init]) => (typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined))
}

const count = (fetchMock: ReturnType<typeof stubApi>, key: string) =>
  calls(fetchMock).filter((call) => call === key).length

function open(path = '/admin/uploads') {
  window.history.replaceState(null, '', path)
  render(<App />)
}

async function openFirst() {
  fireEvent.click(await screen.findByRole('button', { name: /^فتح للقرار: الملف ١،/ }))
  return screen.findByRole('region', { name: /القرار في ملف مرفوع/ })
}

beforeEach(() => {
  stubObjectUrls()
})

afterEach(() => {
  cleanup()
})

describe('the administrator’s uploads: the list', () => {
  it('shows the tab and the waiting uploads to a holder of contract:assign_city', async () => {
    const fetchMock = stubApi(
      routes({
        [WAITING]: list([
          item(),
          item({ id: SECOND_ID, kind: 'new', target: null, contract_id: WAITING_CONTRACT_ID, current_version: null }),
          item({ id: THIRD_ID, kind: 'renewal', document: null, contract_id: null, current_version: null }),
        ]),
      }),
    )
    open()

    const table = await screen.findByRole('table', { name: 'الملفات المرفوعة والقرار فيها' })
    expect(screen.getByRole('link', { name: 'الملفات المرفوعة' })).toHaveAttribute('href', '/admin/uploads')
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(3)
    expect(rows[0]).toHaveTextContent('رافع تجريبي')
    expect(rows[0]).toHaveTextContent('SYN-8001')
    expect(rows[0]).toHaveTextContent('معرض تجريبي')
    expect(rows[0]).toHaveTextContent('٢٧ ديسمبر ٢٠٢٦')
    expect(within(rows[0] as HTMLElement).getByRole('button', { name: /^فتح للقرار: الملف ١،/ })).toBeInTheDocument()
    expect(within(rows[1] as HTMLElement).getByRole('button', { name: /^فتح للقرار: الملف ٢،/ })).toBeInTheDocument()
    // Not loaded yet: nothing to decide on.
    expect(within(rows[2] as HTMLElement).queryByRole('button')).not.toBeInTheDocument()
    expect(rows[2]).toHaveTextContent('لم يُحمَّل المستند بعد')
    // The single item is audited: not asked for before an upload is opened.
    expect(calls(fetchMock)).not.toContain(ONE)
  })

  it('has no tab and no request without contract:assign_city', async () => {
    const fetchMock = stubApi(
      routes({}, { display_name: 'قارئ تجريبي', cities: [RIYADH], permissions: ['contract:read', 'city:manage'] }),
    )
    open()

    expect(await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'الملفات المرفوعة' })).not.toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('/api/admin/uploads'))).toBe(false)
  })

  it.each([
    [403, 'لا تملك صلاحية القرار في الملفات المرفوعة.'],
    [404, 'لا تملك صلاحية القرار في الملفات المرفوعة.'],
    [429, 'حاولت كثيرًا، انتظر قليلًا ثم أعد تحميل الصفحة.'],
    [500, 'تعذّر تحميل الملفات المرفوعة.'],
  ])('a %i on the list gives its own text', async (status, text) => {
    stubApi(routes({ [WAITING]: json({ error: { code: 'x', message: 'SECRET-DETAIL' } }, status) }))
    open()

    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(document.body).not.toHaveTextContent('SECRET-DETAIL')
  })

  it('the filter asks for every upload, and «more» sends the cursor with the same state', async () => {
    const more = 'GET /api/admin/uploads?limit=20&state=all&cursor=next-1'
    const fetchMock = stubApi(
      routes({
        [ALL]: list(
          [
            item({
              state: 'rejected',
              reason_code: 'rejected_by_admin',
              decision: {
                by: { id: '44444444-4444-4444-8444-444444444444', display_name: 'مسؤول آخر' },
                at: '2026-12-28T08:00:00Z',
                reason: 'wrong_target',
              },
            }),
          ],
          'next-1',
        ),
        [more]: list([item({ id: SECOND_ID, state: 'confirmed', decision: null })]),
      }),
    )
    open()
    await screen.findByRole('table')

    fireEvent.change(screen.getByLabelText('المعروض'), { target: { value: 'all' } })
    const row = (await screen.findByText('مسؤول آخر')).closest('tr') as HTMLElement
    expect(row).toHaveTextContent('رفضه مسؤول النظام')
    expect(row).toHaveTextContent('العقد المستهدف خطأ')
    expect(row).toHaveTextContent('لا قرار مطلوب')
    expect(within(row).queryByRole('button')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'عرض المزيد' }))
    await waitFor(() => {
      expect(screen.getAllByRole('row')).toHaveLength(3)
    })
    expect(calls(fetchMock)).toContain(more)
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
  })

  it('a filter change during «more» leaves the button of the new list usable', async () => {
    const more = 'GET /api/admin/uploads?limit=20&state=all&cursor=next-1'
    stubApi(
      routes({
        [WAITING]: list([item()], 'waiting-2'),
        [ALL]: list([item({ id: SECOND_ID })], 'next-1'),
        // Never answered: the request is still on its way when the filter changes.
        [more]: () => new Promise<Response>(() => undefined),
      }),
    )
    open()
    await screen.findByRole('table')
    fireEvent.change(screen.getByLabelText('المعروض'), { target: { value: 'all' } })
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    expect(screen.getByRole('button', { name: 'عرض المزيد' })).toBeDisabled()

    fireEvent.change(screen.getByLabelText('المعروض'), { target: { value: 'awaiting_confirmation' } })
    expect(await screen.findByRole('button', { name: 'عرض المزيد' })).toBeEnabled()
  })

  it('an empty list says so', async () => {
    stubApi(routes({ [WAITING]: list([]) }))
    open()
    expect(await screen.findByText('لا توجد ملفات بانتظار القرار.')).toBeInTheDocument()
  })
})

describe('the administrator’s uploads: a version', () => {
  it('shows the readings beside the confirmed values, with the pages of the uploaded document', async () => {
    const fetchMock = stubApi(routes())
    open()
    const panel = await openFirst()

    const table = await within(panel).findByRole('table', { name: 'القيم المؤكدة للعقد وما قُرئ من النسخة المرفوعة' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('2025-01-01')
    expect(rows[0]).not.toHaveTextContent('يختلف عن المؤكد')
    expect(rows[1]).toHaveTextContent('2025-12-31')
    expect(rows[1]).toHaveTextContent('2026-12-31')
    expect(rows[1]).toHaveTextContent('يختلف عن المؤكد')
    // 48000 and 48000.00 are the same rent.
    expect(rows[2]).not.toHaveTextContent('يختلف عن المؤكد')
    expect(rows[3]).toHaveTextContent('لم يُقرأ')
    expect(rows[5]).toHaveTextContent('معرض الهدف')
    expect(rows[5]).toHaveTextContent('مقترح من اسم الملف')
    expect(within(panel).getByText(/سيظهر العقد «يحتاج مراجعة»/)).toBeInTheDocument()
    expect(panel).toHaveTextContent('النسخة ٣ · ٤ صفحة · النسخة الحالية للعقد: ٢')

    // The page of the first value read, from the upload's own image route.
    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ٢ من المستند المرفوع' })).toBeInTheDocument()
    fireEvent.click(within(panel).getByRole('button', { name: /^اعرض الصفحة ٣ لقيمة الأجرة/ }))
    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ٣ من المستند المرفوع' })).toBeInTheDocument()
    const all = calls(fetchMock)
    expect(all).toContain(IMAGE(2))
    expect(all).toContain(IMAGE(3))
    expect(all.some((call) => call.includes('/api/contracts/'))).toBe(false)
  })

  it('accept sends the current version as shown, once, and lists again', async () => {
    const fetchMock = stubApi(routes({ [WAITING]: sequence(list([item()]), list([])), [ACCEPT]: empty(204) }))
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    const notice = await screen.findByText('قُبلت النسخة ٣ للعقد SYN-8001 وصارت النسخة الحالية.')
    expect(notice).toHaveFocus()
    expect(bodiesOf(fetchMock, ACCEPT)).toEqual([{ current_version: 2 }])
    expect(await screen.findByText('لا توجد ملفات بانتظار القرار.')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /القرار في ملف مرفوع/ })).not.toBeInTheDocument()
  })

  it('while a decision is on its way no other upload can be opened, so its answer closes its own panel', async () => {
    let answer: (response: Response) => void = () => undefined
    stubApi(
      routes({
        [WAITING]: sequence(list([item(), item({ id: SECOND_ID })]), list([item({ id: SECOND_ID })])),
        [ACCEPT]: () =>
          new Promise<Response>((resolve) => {
            answer = resolve
          }),
      }),
    )
    open()
    const panel = await openFirst()
    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))

    // On its way: the other row and the filter wait.
    expect(await screen.findByRole('button', { name: /^فتح للقرار: الملف ٢،/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: /^فتح للقرار: الملف ١،/ })).toBeDisabled()
    expect(screen.getByLabelText('المعروض')).toBeDisabled()

    await act(async () => {
      answer(new Response(null, { status: 204 }))
      await Promise.resolve()
    })
    expect(await screen.findByText('قُبلت النسخة ٣ للعقد SYN-8001 وصارت النسخة الحالية.')).toHaveFocus()
    // Decided: the remaining upload can be opened again.
    expect(await screen.findByRole('button', { name: /^فتح للقرار: الملف ١،/ })).toBeEnabled()
    expect(screen.getByLabelText('المعروض')).toBeEnabled()
  })

  it('after a refused decision the other uploads can be opened again', async () => {
    stubApi(
      routes({
        [WAITING]: list([item(), item({ id: SECOND_ID })]),
        [ACCEPT]: json({ error: { code: 'x' } }, 500),
      }),
    )
    open()
    const panel = await openFirst()
    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    await within(panel).findByRole('alert')
    // The screen hears of it in the effect that follows the panel's own update.
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^فتح للقرار: الملف ٢،/ })).toBeEnabled()
    })
  })

  it('reject needs a reason and a confirmation step, and sends only the code', async () => {
    const fetchMock = stubApi(routes({ [WAITING]: sequence(list([item()]), list([])), [REJECT]: empty(204) }))
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'رفض الملف' }))
    expect(within(panel).getByRole('alert')).toHaveTextContent('اختر سبب الرفض.')
    expect(calls(fetchMock)).not.toContain(REJECT)

    const select = within(panel).getByLabelText('سبب الرفض')
    expect(within(select).getAllByRole('option').map((option) => (option as HTMLOptionElement).value)).toEqual([
      '',
      'wrong_document',
      'wrong_target',
      'wrong_kind',
      'unreadable',
      'superseded',
      'other',
    ])
    fireEvent.change(select, { target: { value: 'wrong_target' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'رفض الملف' }))
    // Nothing is sent before the confirmation; cancel sends nothing either.
    expect(within(panel).getByText(/رفض هذا الملف بسبب «العقد المستهدف خطأ»/)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(REJECT)
    fireEvent.click(within(panel).getByRole('button', { name: 'إلغاء' }))
    expect(calls(fetchMock)).not.toContain(REJECT)

    fireEvent.click(within(panel).getByRole('button', { name: 'رفض الملف' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'تأكيد الرفض' }))
    expect(await screen.findByText(/^رُفض الملف\./)).toHaveFocus()
    expect(bodiesOf(fetchMock, REJECT)).toEqual([{ reason: 'wrong_target' }])
  })

  it('a 409 loads the item again and never resends', async () => {
    const fetchMock = stubApi(
      routes({
        [ONE]: sequence(json(detail()), json(detail({ current_version: 3 }))),
        [ACCEPT]: json({ error: { code: 'conflict', message: 'SECRET-DETAIL' } }, 409),
      }),
    )
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('تغيّرت حالة هذا الملف منذ فتحه')
    // The item as it is now: version 3 is current, so this version 3 can only be rejected.
    expect(await within(panel).findByText(/النسخة الحالية للعقد: ٣/)).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).not.toBeInTheDocument()
    expect(within(panel).getByLabelText('سبب الرفض')).toHaveValue('superseded')
    expect(count(fetchMock, ONE)).toBe(2)
    expect(bodiesOf(fetchMock, ACCEPT)).toEqual([{ current_version: 2 }])
    expect(document.body).not.toHaveTextContent('SECRET-DETAIL')
  })

  it('a 409 on a reject loads the item again and never resends', async () => {
    const fetchMock = stubApi(routes({ [REJECT]: json({ error: { code: 'conflict' } }, 409) }))
    open()
    const panel = await openFirst()

    fireEvent.change(await within(panel).findByLabelText('سبب الرفض'), { target: { value: 'other' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'رفض الملف' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'تأكيد الرفض' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent('تغيّرت حالة هذا الملف منذ فتحه')
    await waitFor(() => {
      expect(count(fetchMock, ONE)).toBe(2)
    })
    // Back at the first step: the administrator decides again.
    expect(await within(panel).findByRole('button', { name: 'رفض الملف' })).toBeInTheDocument()
    expect(count(fetchMock, REJECT)).toBe(1)
  })

  it('409 no_page_images has its own text: nothing reloaded, nothing resent', async () => {
    const fetchMock = stubApi(
      routes({ [ACCEPT]: json({ error: { code: 'no_page_images', message: 'SECRET-DETAIL' } }, 409) }),
    )
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    const alert = await within(panel).findByRole('alert')
    expect(alert).toHaveTextContent('صور صفحات المستند المرفوع غير جاهزة بعد')
    expect(alert).not.toHaveTextContent('تغيّرت حالة')
    expect(count(fetchMock, ONE)).toBe(1)
    expect(count(fetchMock, ACCEPT)).toBe(1)
    // The compare table is still there: the item was not replaced.
    expect(within(panel).getByRole('table')).toBeInTheDocument()
  })

  it('a version without page images offers no accept', async () => {
    const without = { document: { version: 3, page_count: 4, has_page_images: false } }
    stubApi(routes({ [WAITING]: list([item(without)]), [ONE]: json(detail(without)) }))
    open()
    const panel = await openFirst()

    expect(await within(panel).findByText(/صور صفحات المستند المرفوع غير جاهزة بعد/)).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'رفض الملف' })).toBeInTheDocument()
  })

  it.each([
    ['below the current version', 2, 3],
    ['equal to the current version', 3, 3],
  ])('a waiting version %s offers reject only, with «superseded» chosen', async (_name, version, current) => {
    const lower = { document: { version, page_count: 4, has_page_images: true }, current_version: current }
    const fetchMock = stubApi(
      routes({
        [WAITING]: sequence(list([item(lower)]), list([])),
        [ONE]: json(detail(lower)),
        [REJECT]: empty(204),
      }),
    )
    open()
    const panel = await openFirst()

    expect(await within(panel).findByText(/يمكن رفضها فقط/)).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).not.toBeInTheDocument()
    expect(within(panel).getByLabelText('سبب الرفض')).toHaveValue('superseded')
    fireEvent.click(within(panel).getByRole('button', { name: 'رفض الملف' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'تأكيد الرفض' }))
    await screen.findByText(/^رُفض الملف\./)
    expect(bodiesOf(fetchMock, REJECT)).toEqual([{ reason: 'superseded' }])
    expect(calls(fetchMock)).not.toContain(ACCEPT)
  })

  it('a 404 on the decision says the upload is gone and lists again', async () => {
    const fetchMock = stubApi(routes({ [ACCEPT]: json({ error: { code: 'not_found' } }, 404) }))
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    expect(await screen.findByText('لم يعد هذا الملف متاحًا للقرار. حُدّثت القائمة.')).toBeInTheDocument()
    await waitFor(() => {
      expect(count(fetchMock, WAITING)).toBe(2)
    })
    expect(count(fetchMock, ACCEPT)).toBe(1)
  })

  it.each([
    [403, 'لا تملك صلاحية القرار في الملفات المرفوعة.'],
    [422, 'رفض الخادم الطلب. لم يُحفظ شيء.'],
    [429, 'حاولت كثيرًا، انتظر قليلًا ثم أعد المحاولة.'],
    [500, 'تعذّر تنفيذ الإجراء. حاول مرة أخرى.'],
  ])('a %i on accept gives its own text and keeps the item', async (status, text) => {
    const fetchMock = stubApi(routes({ [ACCEPT]: json({ error: { code: 'x', message: 'SECRET-DETAIL' } }, status) }))
    open()
    const panel = await openFirst()

    fireEvent.click(await within(panel).findByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }))
    expect(await within(panel).findByRole('alert')).toHaveTextContent(text)
    expect(document.body).not.toHaveTextContent('SECRET-DETAIL')
    expect(within(panel).getByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).toBeEnabled()
    expect(count(fetchMock, ONE)).toBe(1)
  })

  it('a 404 on the single item says it is gone', async () => {
    stubApi(routes({ [ONE]: json({ error: { code: 'not_found' } }, 404) }))
    open()
    const panel = await openFirst()
    expect(await within(panel).findByRole('alert')).toHaveTextContent('لم يعد هذا الملف متاحًا للقرار.')
    expect(within(panel).queryByRole('button', { name: 'رفض الملف' })).not.toBeInTheDocument()
  })

  it('«close» returns focus to the button that opened the upload', async () => {
    stubApi(routes())
    open()
    const panel = await openFirst()
    await within(panel).findByRole('table')

    fireEvent.click(within(panel).getByRole('button', { name: 'إغلاق' }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /^فتح للقرار: الملف ١،/ })).toHaveFocus()
    })
  })
})

describe('the administrator’s uploads: a new contract and a renewal', () => {
  const fresh = item({ kind: 'new', target: null, contract_id: WAITING_CONTRACT_ID, current_version: null })
  const renewal = item({ kind: 'renewal', contract_id: WAITING_CONTRACT_ID, current_version: null })

  it('a new contract links to the confirmation by the upload’s ID alone, and reads no single item', async () => {
    const fetchMock = stubApi(routes({ [WAITING]: list([fresh]) }))
    open()
    const panel = await openFirst()

    // Nothing but the upload's ID: the confirmation asks the server for the rest.
    expect(within(panel).getByRole('link', { name: 'متابعة إلى تأكيد العقد' })).toHaveAttribute(
      'href',
      `/admin/pending?upload=${UPLOAD_ID}`,
    )
    expect(within(panel).queryByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).not.toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'رفض الملف' })).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(ONE)
  })

  it.each([
    ['a new contract', fresh],
    ['a renewal', renewal],
  ])('%s shows the pages of the uploaded document, one request per page shown', async (_name, shown) => {
    const fetchMock = stubApi(routes({ [WAITING]: list([shown]) }))
    open()
    const panel = await openFirst()

    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من المستند المرفوع' })).toBeInTheDocument()
    const pictures = () => calls(fetchMock).filter((call) => call.includes('/pages/'))
    // Only the page shown, from the upload's own route; the other pages are not asked for.
    expect(pictures()).toEqual([IMAGE(1)])
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ٢ من المستند المرفوع' })).toBeInTheDocument()
    expect(pictures()).toEqual([IMAGE(1), IMAGE(2)])
    expect(calls(fetchMock).some((call) => call.includes('/api/contracts/'))).toBe(false)
    expect(calls(fetchMock)).not.toContain(ONE)
  })

  it('a document without page images says so and asks for no picture', async () => {
    const fetchMock = stubApi(
      routes({ [WAITING]: list([{ ...fresh, document: { version: 1, page_count: 4, has_page_images: false } }]) }),
    )
    open()
    const panel = await openFirst()

    expect(within(panel).getByText(/صور صفحات المستند المرفوع غير جاهزة بعد، فلا يمكن عرضه هنا الآن/)).toBeInTheDocument()
    expect(within(panel).getByRole('button', { name: 'رفض الملف' })).toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('/pages/'))).toBe(false)
  })

  it('a renewal links by the upload’s ID alone, and can be rejected here', async () => {
    const fetchMock = stubApi(routes({ [WAITING]: sequence(list([renewal]), list([])), [REJECT]: empty(204) }))
    open()
    const panel = await openFirst()

    expect(within(panel).getByRole('link', { name: 'متابعة إلى تأكيد العقد' })).toHaveAttribute(
      'href',
      `/admin/pending?upload=${UPLOAD_ID}`,
    )
    fireEvent.change(within(panel).getByLabelText('سبب الرفض'), { target: { value: 'wrong_kind' } })
    fireEvent.click(within(panel).getByRole('button', { name: 'رفض الملف' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'تأكيد الرفض' }))
    await screen.findByText(/^رُفض الملف\./)
    expect(bodiesOf(fetchMock, REJECT)).toEqual([{ reason: 'wrong_kind' }])
  })
})

describe('the administrator’s uploads: what the API sends', () => {
  it('the query carries the state only when it is not the default', () => {
    expect(adminUploadsQuery('awaiting_confirmation', null)).toBe('limit=20')
    expect(adminUploadsQuery('all', 'c 1')).toBe('limit=20&state=all&cursor=c+1')
  })

  it('reads an item, and keeps a reason code only on a rejected one', () => {
    expect(parseAdminUpload(item({ reason_code: 'encrypted' }))?.reasonCode).toBeNull()
    expect(parseAdminUpload(item({ state: 'rejected', reason_code: 'encrypted' }))?.reasonCode).toBe('encrypted')
    expect(parseAdminUpload(item({ state: 'brand_new_state' }))?.state).toBe('brand_new_state')
  })

  it.each([
    ['an id that is not a UUID', { id: '../x' }],
    ['an unknown kind', { kind: 'other' }],
    ['a contract id that is not a UUID', { contract_id: '../x' }],
    ['a target without a number', { target: { contract_id: TARGET_ID, city: RIYADH } }],
    ['a target id that is not a UUID', { target: { ...TARGET, contract_id: '../x' } }],
    ['a document without page images flag', { document: { version: 1, page_count: 2 } }],
    ['a negative version', { current_version: -1 }],
    ['no uploader', { uploader: null }],
    ['a decision without a person', { decision: { by: null, at: '2026-12-28T08:00:00Z', reason: null } }],
  ])('refuses %s', (_name, change) => {
    expect(parseAdminUpload(item(change))).toBeNull()
  })

  it('the single item: the three keys may be absent or null; malformed ones are refused', () => {
    expect(parseAdminUploadDetail(item({ kind: 'new' }))).toMatchObject({ readings: null, confirmed: null, showroom: null })
    expect(parseAdminUploadDetail(detail({ readings: null, confirmed: null, showroom: null }))).toMatchObject({
      readings: null,
      confirmed: null,
      showroom: null,
    })
    expect(parseAdminUploadDetail(detail())?.readings?.annual_rent).toEqual({ value: '48000.00', page: 3, confidence: 0.9 })
    expect(parseAdminUploadDetail(detail({ readings: { start_date: null } }))).toBeNull()
    expect(parseAdminUploadDetail(detail({ confirmed: { start_date: 'x' } }))).toBeNull()
    expect(parseAdminUploadDetail(detail({ showroom: { name: 1, suggested: null } }))).toBeNull()
  })
})
