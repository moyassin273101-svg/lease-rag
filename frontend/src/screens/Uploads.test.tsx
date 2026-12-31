// Uploading contracts and the caller's own uploads (P-23, contract:upload). Every value is
// synthetic (CLAUDE.md rule 15); the "PDF" is five bytes of a header.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { parseRetryAfter, parseUpload, type UploadItem } from '../api/uploads'
import { calls, json, jsonResponse, stubApi, urlOf, type Handler, type Routes } from '../test/stubApi'
import { pollShown } from './UploadsScreen'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const CITIES = 'GET /api/cities'
const LIST = 'GET /api/uploads?limit=20'
const POST = 'POST /api/uploads'
const TARGETS = 'GET /api/contracts?limit=20&scope=upload_target&q=SYN-8'

const RIYADH_ID = '11111111-1111-4111-8111-111111111111'
const RIYADH = { id: RIYADH_ID, code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: '22222222-2222-4222-8222-222222222222', code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }
const UPLOAD_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
const TARGET_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'

const UPLOADER = { display_name: 'رافع تجريبي', cities: [RIYADH], permissions: ['contract:read', 'contract:upload'] }
const ADMIN = {
  display_name: 'مسؤول تجريبي',
  cities: [],
  permissions: ['contract:read', 'contract:read_all', 'contract:upload', 'contract:assign_city'],
}

const item = (change: Record<string, unknown> = {}) => ({
  id: UPLOAD_ID,
  kind: 'new',
  city: RIYADH,
  state: 'queued',
  reason_code: null,
  showroom_suggested: 'معرض تجريبي',
  created_at: '2026-12-27T09:00:00Z',
  target_contract_number: null,
  contract_id: null,
  ...change,
})

const TARGET = {
  id: TARGET_ID,
  contract_number: 'SYN-8001',
  showroom_name: 'معرض الهدف',
  city: RIYADH,
  status: 'active',
  renewed_by: null,
  renewal_confirmed: false,
  effective_from: '2025-01-01',
  effective_to: '2025-12-31',
  unconfirmed: [],
  archived: false,
}

const list = (items: unknown[], next: string | null = null, retryAfter?: string): Handler => () =>
  new Response(JSON.stringify({ items, next_cursor: next }), {
    status: 200,
    headers: { 'Content-Type': 'application/json', ...(retryAfter === undefined ? {} : { 'Retry-After': retryAfter }) },
  })

function routes(me: unknown, extra: Routes = {}): Routes {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(me), [LIST]: list([]), ...extra }
}

function open(path = '/uploads') {
  window.history.replaceState(null, '', path)
  render(<App />)
}

const pdf = (name = 'معرض تجريبي.pdf', type = 'application/pdf') =>
  new File([new Uint8Array([0x25, 0x50, 0x44, 0x46, 0x2d, 0x31])], name, { type })

function choose(file: File) {
  fireEvent.change(screen.getByLabelText(/ملف العقد/), { target: { files: [file] } })
}

function sent(fetchMock: ReturnType<typeof stubApi>): FormData {
  const call = fetchMock.mock.calls.find(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === POST)
  const body = call?.[1]?.body
  if (!(body instanceof FormData)) {
    throw new Error('no multipart upload was sent')
  }
  return body
}

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('uploads: permission and cities', () => {
  it('shows neither the menu item nor the screen without contract:upload, and asks for nothing', async () => {
    const fetchMock = stubApi(routes({ ...UPLOADER, permissions: ['contract:read'] }))
    open()
    expect(await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'رفع العقود' })).not.toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('/uploads'))).toBe(false)
  })

  it('an uploader gets exactly the cities of /me and never asks for the city list', async () => {
    const fetchMock = stubApi(routes(UPLOADER))
    open()
    const city = await screen.findByLabelText('المدينة')
    expect(within(city).getAllByRole('option').map((option) => option.textContent)).toEqual(['اختر المدينة', 'الرياض'])
    expect(screen.getByRole('link', { name: 'رفع العقود' })).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CITIES)
  })

  it('with contract:assign_city too, the cities are the server\'s active list', async () => {
    const fetchMock = stubApi(routes(ADMIN, { [CITIES]: json({ items: [RIYADH, JEDDAH] }) }))
    open()
    const city = await screen.findByLabelText('المدينة')
    expect(within(city).getAllByRole('option').map((option) => option.textContent)).toEqual([
      'اختر المدينة',
      'الرياض',
      'جدة',
    ])
    expect(calls(fetchMock)).toContain(CITIES)
  })

  it('an uploader with no city cannot upload a new contract, only a version or a renewal', async () => {
    stubApi(routes({ ...UPLOADER, cities: [] }))
    open()
    expect(await screen.findByText('لا توجد مدينة مسندة إليك، فلا يمكنك رفع عقد جديد.')).toBeInTheDocument()
    expect(screen.queryByRole('radio', { name: 'عقد جديد' })).not.toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' })).toBeChecked()
    expect(screen.queryByLabelText('المدينة')).not.toBeInTheDocument()
  })

  it('a 403 on the list (the grant was taken away) hides the form', async () => {
    stubApi(routes(UPLOADER, { [LIST]: json({ error: { code: 'forbidden' } }, 403) }))
    open()
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية رفع العقود.')
    expect(screen.queryByRole('form', { name: 'رفع عقد' })).not.toBeInTheDocument()
  })
})

describe('uploads: sending a file', () => {
  it('a new contract sends exactly file, kind and city_id, and shows the accepted upload as queued', async () => {
    const fetchMock = stubApi(routes(UPLOADER, { [POST]: json(item(), 202) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))

    expect(await screen.findByText(/استُلم الملف وهو في الانتظار/)).toBeInTheDocument()
    const form = sent(fetchMock)
    expect([...form.keys()].sort()).toEqual(['city_id', 'file', 'kind'])
    expect(form.get('kind')).toBe('new')
    expect(form.get('city_id')).toBe(RIYADH_ID)
    const file = form.get('file')
    expect(file).toBeInstanceOf(File)
    expect((file as File).type).toBe('application/pdf')
    expect((file as File).name).toBe('معرض تجريبي.pdf')
    // No content type is set by hand: the browser adds the multipart boundary.
    const init = fetchMock.mock.calls.find(([input, i]) => `${i?.method ?? 'GET'} ${urlOf(input)}` === POST)?.[1]
    expect(init?.headers).toEqual({ Accept: 'application/json' })
    expect(init?.credentials).toBe('same-origin')

    const table = screen.getByRole('table', { name: 'ملفاتي المرفوعة' })
    const row = within(table).getAllByRole('row')[1]
    expect(row).toHaveTextContent('عقد جديد')
    expect(row).toHaveTextContent('الرياض')
    expect(row).toHaveTextContent('معرض تجريبي')
    expect(row).toHaveTextContent('في الانتظار')
    // The file field is empty again.
    expect(screen.getByLabelText<HTMLInputElement>(/ملف العقد/).files?.length ?? 0).toBe(0)
  })

  it('a PDF the system gave no type is still declared application/pdf', async () => {
    const fetchMock = stubApi(routes(UPLOADER, { [POST]: json(item(), 202) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf('scan.pdf', ''))
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    await screen.findByText(/استُلم الملف/)
    expect((sent(fetchMock).get('file') as File).type).toBe('application/pdf')
  })

  it('a version sends file, kind and contract_id of the picked target, and no city', async () => {
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [TARGETS]: json({ items: [TARGET], next_cursor: null }),
        [POST]: json(item({ kind: 'version', target_contract_number: 'SYN-8001' }), 202),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: ' SYN-8 ' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث عن العقد' }))
    fireEvent.click(await screen.findByRole('radio', { name: /SYN-8001/ }))
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))

    await screen.findByText(/استُلم الملف/)
    const form = sent(fetchMock)
    expect([...form.keys()].sort()).toEqual(['contract_id', 'file', 'kind'])
    expect(form.get('kind')).toBe('version')
    expect(form.get('contract_id')).toBe(TARGET_ID)
    const row = within(screen.getByRole('table', { name: 'ملفاتي المرفوعة' })).getAllByRole('row')[1]
    expect(row).toHaveTextContent('نسخة جديدة لعقد موجود')
    expect(row).toHaveTextContent('SYN-8001')
  })

  describe('a contract that was renewed before, as a target', () => {
    const RENEWED_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd2'
    const RENEWED = { ...TARGET, id: RENEWED_ID, contract_number: 'SYN-8002', status: 'renewed' }
    const both = () => ({ [TARGETS]: json({ items: [TARGET, RENEWED], next_cursor: null }) })
    const search = () => {
      fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'SYN-8' } })
      fireEvent.click(screen.getByRole('button', { name: 'بحث عن العقد' }))
    }

    it('cannot be chosen for a renewal, and says why', async () => {
      const fetchMock = stubApi(routes(UPLOADER, both()))
      open()
      fireEvent.click(await screen.findByRole('radio', { name: 'تجديد لعقد موجود' }))
      search()

      const renewed = await screen.findByRole('radio', { name: /SYN-8002/ })
      expect(renewed).toBeDisabled()
      expect(renewed).toHaveAccessibleName(/مجدد من قبل/)
      // A contract with no renewal stays selectable and is not marked.
      const open_ = screen.getByRole('radio', { name: /SYN-8001/ })
      expect(open_).toBeEnabled()
      expect(open_).not.toHaveAccessibleName(/مجدد من قبل/)

      choose(pdf())
      fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
      expect(await screen.findByText('ابحث عن العقد المستهدف واختره.')).toBeInTheDocument()
      expect(calls(fetchMock)).not.toContain(POST)
    })

    it('stays selectable for a new version, unmarked, and is sent', async () => {
      const fetchMock = stubApi(
        routes(UPLOADER, { ...both(), [POST]: json(item({ kind: 'version', target_contract_number: 'SYN-8002' }), 202) }),
      )
      open()
      fireEvent.click(await screen.findByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
      search()

      const renewed = await screen.findByRole('radio', { name: /SYN-8002/ })
      expect(renewed).toBeEnabled()
      expect(renewed).not.toHaveAccessibleName(/مجدد من قبل/)
      fireEvent.click(renewed)
      choose(pdf())
      fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
      await screen.findByText('استُلم الملف وهو في الانتظار. تظهر حالته في القائمة أدناه.')
      expect(sent(fetchMock).get('contract_id')).toBe(RENEWED_ID)
      expect(sent(fetchMock).get('kind')).toBe('version')
    })

    it('switching from a new version to a renewal clears it; another target is kept', async () => {
      const fetchMock = stubApi(routes(UPLOADER, both()))
      open()
      fireEvent.click(await screen.findByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
      search()
      fireEvent.click(await screen.findByRole('radio', { name: /SYN-8002/ }))
      expect(screen.getByRole('radio', { name: /SYN-8002/ })).toBeChecked()

      fireEvent.click(screen.getByRole('radio', { name: 'تجديد لعقد موجود' }))
      const renewed = screen.getByRole('radio', { name: /SYN-8002/ })
      expect(renewed).not.toBeChecked()
      expect(renewed).toBeDisabled()
      choose(pdf())
      fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
      expect(await screen.findByText('ابحث عن العقد المستهدف واختره.')).toBeInTheDocument()
      expect(calls(fetchMock)).not.toContain(POST)

      // A target that can be renewed survives the same switch, in both directions.
      fireEvent.click(screen.getByRole('radio', { name: /SYN-8001/ }))
      fireEvent.click(screen.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
      expect(screen.getByRole('radio', { name: /SYN-8001/ })).toBeChecked()
      fireEvent.click(screen.getByRole('radio', { name: 'تجديد لعقد موجود' }))
      expect(screen.getByRole('radio', { name: /SYN-8001/ })).toBeChecked()
    })
  })

  it('a target picked before the kind went to a new contract and back is not sent: it must be picked again', async () => {
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [TARGETS]: json({ items: [TARGET], next_cursor: null }),
        [POST]: json(item({ kind: 'renewal', target_contract_number: 'SYN-8001' }), 202),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'SYN-8' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث عن العقد' }))
    fireEvent.click(await screen.findByRole('radio', { name: /SYN-8001/ }))
    // The picker leaves the form with its results, then comes back empty.
    fireEvent.click(screen.getByRole('radio', { name: 'عقد جديد' }))
    fireEvent.click(screen.getByRole('radio', { name: 'تجديد لعقد موجود' }))
    expect(screen.queryByRole('radio', { name: /SYN-8001/ })).not.toBeInTheDocument()
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('ابحث عن العقد المستهدف واختره.')
    expect(calls(fetchMock)).not.toContain(POST)
  })

  it('a form removed while the file is read sends nothing afterwards', async () => {
    const fetchMock = stubApi(routes(UPLOADER, { [POST]: json(item(), 202) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    cleanup()
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(calls(fetchMock)).not.toContain(POST)
  })

  it('an upload accepted before the first list arrived stays when that older answer comes', async () => {
    let answer: (response: Response) => void = () => undefined
    stubApi(
      routes(UPLOADER, {
        [LIST]: () => new Promise<Response>((resolve) => { answer = resolve }),
        [POST]: json(item(), 202),
      }),
    )
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    await screen.findByText(/استُلم الملف وهو في الانتظار/)
    // The list answer was made before the upload: it does not know it.
    await act(async () => {
      answer(jsonResponse({ items: [], next_cursor: null }))
      await Promise.resolve()
    })
    const table = await screen.findByRole('table', { name: 'ملفاتي المرفوعة' })
    expect(within(table).getAllByRole('row')[1]).toHaveTextContent('في الانتظار')
    expect(screen.queryByText('لم ترفع أي ملف بعد.')).not.toBeInTheDocument()
  })

  it('Enter in the target search searches and does not send the upload form', async () => {
    const fetchMock = stubApi(routes(UPLOADER, { [TARGETS]: json({ items: [], next_cursor: null }) }))
    open()
    fireEvent.click(await screen.findByRole('radio', { name: 'تجديد لعقد موجود' }))
    const input = screen.getByLabelText('رقم العقد أو اسم المعرض')
    fireEvent.change(input, { target: { value: 'SYN-8' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    expect(await screen.findByText('لا يوجد عقد مطابق يمكنك الرفع إليه.')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(TARGETS)
    expect(calls(fetchMock)).not.toContain(POST)
  })

  it.each([
    ['no file', null, 'اختر ملف PDF.'],
    ['an empty file', new File([], 'empty.pdf', { type: 'application/pdf' }), 'الملف فارغ.'],
    ['a file that does not begin as a PDF', new File(['hello'], 'note.pdf', { type: 'application/pdf' }), 'الملف ليس PDF.'],
  ])('refuses %s before any request', async (_name, file, text) => {
    const fetchMock = stubApi(routes(UPLOADER))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    if (file !== null) {
      choose(file)
    }
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText(text)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(POST)
  })

  it('refuses a file over 20 MB before any request', async () => {
    const fetchMock = stubApi(routes(UPLOADER))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    const big = pdf()
    Object.defineProperty(big, 'size', { value: 20 * 1024 * 1024 + 1 })
    choose(big)
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText('الملف أكبر من ٢٠ ميغابايت.')).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(POST)
  })

  it('needs a city for a new contract and a target for a version', async () => {
    const fetchMock = stubApi(routes(UPLOADER))
    open()
    await screen.findByLabelText('المدينة')
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText('اختر المدينة.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' }))
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText('ابحث عن العقد المستهدف واختره.')).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(POST)
  })

  const refused = (status: number, body: unknown = { error: { code: 'x', message: 'm', request_id: 'req-9' } }, headers: Record<string, string> = {}): Handler => () =>
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } })

  it.each<[string, Handler, string]>([
    ['413', refused(413), 'الملف أكبر من ٢٠ ميغابايت. لم يُحفظ شيء.'],
    ['415', refused(415), 'الملف ليس PDF. لم يُحفظ شيء.'],
    ['429 with seconds', refused(429, undefined, { 'Retry-After': '45' }), 'وصلت إلى أحد حدود الرفع، ولم يُحفظ شيء. حاول مرة أخرى بعد ٤٥ ثانية.'],
    ['429 with a long pause', refused(429, undefined, { 'Retry-After': '1800' }), 'حاول مرة أخرى بعد ٣٠ دقيقة.'],
    // The contract's values: 5 for too many uploads at once, 3600 when the disk is low.
    ['429 while other uploads run', refused(429, undefined, { 'Retry-After': '5' }), 'حاول مرة أخرى بعد ٥ ثانية.'],
    ['429 with an hour', refused(429, undefined, { 'Retry-After': '3600' }), 'حاول مرة أخرى بعد ٦٠ دقيقة.'],
    ['408', refused(408, { error: { code: 'upload_timeout', message: 'm' } }), 'لم يصل الملف كاملًا في الوقت المسموح، ولم يُحفظ شيء. حاول مرة أخرى.'],
    ['429 without a usable header', refused(429, undefined, { 'Retry-After': 'Wed, 21 Oct 2026 07:28:00 GMT' }), 'حاول مرة أخرى لاحقًا.'],
    ['404', refused(404), 'لا يمكن الرفع إلى هذه المدينة. لم يُحفظ شيء.'],
    ['403', refused(403), 'لا تملك صلاحية رفع العقود.'],
    [
      '422 with fields',
      refused(422, { error: { code: 'validation_error', details: [{ field: 'city_id', loc: ['x'] }, { field: 'surprise' }] } }),
      'رفض الخادم المدينة. لم يُحفظ شيء.',
    ],
    ['422 without details', refused(422, { error: { code: 'validation_error' } }), 'رفض الخادم الطلب. لم يُحفظ شيء.'],
    ['500', refused(500), 'تعذّر رفع الملف. حاول مرة أخرى.'],
  ])('a %s answer gives its own message and shows nothing of the body', async (_name, handler, text) => {
    stubApi(routes(UPLOADER, { [POST]: handler }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(text)
    expect(alert).not.toHaveTextContent('surprise')
    expect(screen.queryByRole('table', { name: 'ملفاتي المرفوعة' })).not.toBeInTheDocument()
  })

  it('a 500 shows the request ID for support', async () => {
    stubApi(routes(UPLOADER, { [POST]: refused(500) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText('req-9')).toBeInTheDocument()
  })

  it('a 200 says the file was uploaded before and shows that earlier upload', async () => {
    stubApi(routes(UPLOADER, { [POST]: json(item({ state: 'awaiting_confirmation' }), 200) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    expect(await screen.findByText(/سبق أن رفعت هذا الملف للغرض نفسه/)).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'ملفاتي المرفوعة' })).toHaveTextContent('بانتظار التأكيد')
  })

  it('a 401 ends the session', async () => {
    stubApi(routes(UPLOADER, { [POST]: refused(401), 'GET /api/auth/dev-users': json({ users: [] }) }))
    open()
    fireEvent.change(await screen.findByLabelText('المدينة'), { target: { value: RIYADH_ID } })
    choose(pdf())
    fireEvent.click(screen.getByRole('button', { name: 'رفع الملف' }))
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe('/login')
    })
  })
})

describe('uploads: the list', () => {
  const SECOND = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
  const THIRD = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc3'
  const FOURTH = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc4'

  it('shows each state, the reason of a rejection as text, and a contract link only when the server names one', async () => {
    stubApi(
      routes(UPLOADER, {
        [LIST]: list([
          item({ state: 'confirmed', contract_id: TARGET_ID }),
          item({ id: SECOND, state: 'rejected', reason_code: 'encrypted', showroom_suggested: null }),
          item({ id: THIRD, state: 'rejected', reason_code: 'brand_new_code' }),
          item({ id: FOURTH, state: 'on_hold' }),
        ]),
      }),
    )
    open()
    const table = await screen.findByRole('table', { name: 'ملفاتي المرفوعة' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('مؤكد')
    expect(within(rows[0] as HTMLElement).getByRole('link', { name: 'فتح العقد' })).toHaveAttribute(
      'href',
      `/contracts/${TARGET_ID}`,
    )
    expect(rows[0]).toHaveTextContent('٢٧ ديسمبر ٢٠٢٦')
    expect(rows[1]).toHaveTextContent('مرفوض')
    expect(rows[1]).toHaveTextContent('الملف محمي بكلمة مرور')
    expect(within(rows[1] as HTMLElement).queryByRole('link')).not.toBeInTheDocument()
    // An unknown reason or state gets a generic text, never the code.
    expect(rows[2]).toHaveTextContent('رُفض الملف.')
    expect(table).not.toHaveTextContent('brand_new_code')
    expect(rows[3]).toHaveTextContent('حالة غير معروفة')
    expect(table).not.toHaveTextContent('on_hold')
  })

  it('try_again_later does not ask the user to upload again', async () => {
    stubApi(routes(UPLOADER, { [LIST]: list([item({ state: 'rejected', reason_code: 'try_again_later' })]) }))
    open()
    const table = await screen.findByRole('table', { name: 'ملفاتي المرفوعة' })
    expect(table).toHaveTextContent('لا تُعد رفعه؛ سيعيد مسؤول النظام تشغيله.')
  })

  it.each([
    ['page_image_too_large', 'امسح المستند من جديد بدقة أقل'],
    ['upload_again', 'ارفعه من جديد؛ لا يُحتسب ذلك من حدّك اليومي.'],
    ['rejected_by_admin', 'رفضه مسؤول النظام. يمكن رفع الملف من جديد بالاختيار الصحيح.'],
  ])('the reason %s has its own text', async (code, text) => {
    stubApi(routes(UPLOADER, { [LIST]: list([item({ state: 'rejected', reason_code: code })]) }))
    open()
    const table = await screen.findByRole('table', { name: 'ملفاتي المرفوعة' })
    expect(table).toHaveTextContent(text)
    expect(table).not.toHaveTextContent(code)
  })

  it('loads the next page with the cursor', async () => {
    const NEXT = 'GET /api/uploads?limit=20&cursor=c2'
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [LIST]: list([item({ state: 'confirmed' })], 'c2'),
        [NEXT]: list([item({ id: SECOND, state: 'rejected', reason_code: 'duplicate' })]),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    expect(await screen.findByText('هذا الملف موجود في النظام من قبل.')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(NEXT)
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
  })

  it('a 403 on a further page (the grant was taken away) removes the uploads and the form', async () => {
    stubApi(
      routes(UPLOADER, {
        [LIST]: list([item({ state: 'confirmed' })], 'c2'),
        'GET /api/uploads?limit=20&cursor=c2': json({ error: { code: 'forbidden' } }, 403),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية رفع العقود.')
    expect(screen.queryByRole('table', { name: 'ملفاتي المرفوعة' })).not.toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'رفع عقد' })).not.toBeInTheDocument()
  })

  it('a malformed item makes the list an error', async () => {
    stubApi(routes(UPLOADER, { [LIST]: list([item({ city: null })]) }))
    open()
    expect(await screen.findByText('تعذّر تحميل ملفاتك المرفوعة.')).toBeInTheDocument()
  })
})

describe('uploads: polling', () => {
  const polls = (fetchMock: ReturnType<typeof stubApi>) => calls(fetchMock).filter((call) => call === LIST).length

  async function advance(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }

  function sequence(...bodies: unknown[][]): Handler {
    let index = 0
    return () => {
      const body = bodies[Math.min(index, bodies.length - 1)] ?? []
      index += 1
      return jsonResponse({ items: body, next_cursor: null })
    }
  }

  it('polls one list request after 2 s, doubles the pause while nothing changes, starts again at 2 s on a change, and stops when nothing can move', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [LIST]: sequence(
          [item()],
          [item()], // unchanged: next pause 4 s
          [item({ state: 'processing' })], // changed: next pause 2 s
          [item({ state: 'awaiting_confirmation' })], // only an administrator can change it now
        ),
      }),
    )
    open()
    await screen.findByText('في الانتظار')
    expect(polls(fetchMock)).toBe(1)
    await advance(1000)
    expect(polls(fetchMock)).toBe(1)
    await advance(1500)
    expect(polls(fetchMock)).toBe(2)
    // Unchanged: the next poll comes after 4 s, not 2 s.
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
    await advance(2000)
    expect(polls(fetchMock)).toBe(3)
    expect(await screen.findByText('قيد المعالجة')).toBeInTheDocument()
    // Changed: 2 s again.
    await advance(2500)
    expect(polls(fetchMock)).toBe(4)
    expect(await screen.findByText('بانتظار التأكيد')).toBeInTheDocument()
    await advance(120_000)
    expect(polls(fetchMock)).toBe(4)
    // Never one request per file.
    expect(calls(fetchMock).some((call) => call.includes(`/uploads/${UPLOAD_ID}`))).toBe(false)
  })

  it('does not poll a list where nothing is queued or processing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(routes(UPLOADER, { [LIST]: list([item({ state: 'confirmed' }), item({ id: 'cccccccc-cccc-4ccc-8ccc-ccccccccccc9', state: 'rejected', reason_code: 'damaged' })]) }))
    open()
    await screen.findByText('مؤكد')
    await advance(120_000)
    expect(polls(fetchMock)).toBe(1)
  })

  it('waits for the server\'s Retry-After when it is longer than its own pause', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(routes(UPLOADER, { [LIST]: list([item()], null, '10') }))
    open()
    await screen.findByText('في الانتظار')
    await advance(8000)
    expect(polls(fetchMock)).toBe(1)
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
  })

  it('does not poll while the tab is hidden, and goes on when it is shown again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = stubApi(routes(UPLOADER, { [LIST]: list([item()]) }))
    let state: DocumentVisibilityState = 'visible'
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => state)
    open()
    await screen.findByText('في الانتظار')
    state = 'hidden'
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await advance(60_000)
    expect(polls(fetchMock)).toBe(1)
    state = 'visible'
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'))
    })
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
  })

  it('a failed poll shows no error and the next one waits longer', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let served = 0
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [LIST]: () => {
          served += 1
          return served === 2 ? new Response(null, { status: 500 }) : jsonResponse({ items: [item()], next_cursor: null })
        },
      }),
    )
    open()
    await screen.findByText('في الانتظار')
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByText('في الانتظار')).toBeInTheDocument()
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
    await advance(2000)
    expect(polls(fetchMock)).toBe(3)
  })

  it('a 429 on a poll shows nothing, and the next poll waits for its Retry-After', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let served = 0
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [LIST]: () => {
          served += 1
          return served === 2
            ? new Response(null, { status: 429, headers: { 'Retry-After': '20' } })
            : jsonResponse({ items: [item()], next_cursor: null })
        },
      }),
    )
    open()
    await screen.findByText('في الانتظار')
    await advance(2500)
    expect(polls(fetchMock)).toBe(2)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    // Its own pause would be 4 s now: the server asked for 20.
    await advance(15000)
    expect(polls(fetchMock)).toBe(2)
    await advance(5500)
    expect(polls(fetchMock)).toBe(3)
  })

  it('the Retry-After of a further page holds the next poll too', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const SECOND = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
    const fetchMock = stubApi(
      routes(UPLOADER, {
        [LIST]: list([item()], 'c2'),
        'GET /api/uploads?limit=20&cursor=c2': list([item({ id: SECOND, state: 'confirmed' })], null, '30'),
      }),
    )
    open()
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    await screen.findByText('مؤكد')
    await advance(10000)
    expect(polls(fetchMock)).toBe(1)
    await advance(20500)
    expect(polls(fetchMock)).toBe(2)
  })

  it('a poll on its way when a further page is asked for is dropped: it cannot replace the list', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const SECOND = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
    let served = 0
    let poll: (response: Response) => void = () => undefined
    let more: (response: Response) => void = () => undefined
    stubApi(
      routes(UPLOADER, {
        [LIST]: () => {
          served += 1
          return served === 1
            ? jsonResponse({ items: [item()], next_cursor: 'c2' })
            : new Promise<Response>((resolve) => { poll = resolve })
        },
        'GET /api/uploads?limit=20&cursor=c2': () => new Promise<Response>((resolve) => { more = resolve }),
      }),
    )
    open()
    await screen.findByText('في الانتظار')
    await advance(2100)
    expect(served).toBe(2)
    fireEvent.click(screen.getByRole('button', { name: 'عرض المزيد' }))
    await act(async () => {
      // The older poll answers first, with a list that has neither upload.
      poll(jsonResponse({ items: [], next_cursor: null }))
      await Promise.resolve()
      more(jsonResponse({ items: [item({ id: SECOND, state: 'confirmed' })], next_cursor: null }))
      await Promise.resolve()
    })
    await screen.findByText('مؤكد')
    expect(screen.getByText('في الانتظار')).toBeInTheDocument()
  })

  it('with more than 100 uploads shown, a poll follows the cursor only as far as an upload that can still move', async () => {
    const shown = (moving: number | null): UploadItem[] =>
      Array.from({ length: 150 }, (_, index) => {
        const parsed = parseUpload(
          item({
            id: `cccccccc-cccc-4ccc-8ccc-${String(index).padStart(12, '0')}`,
            state: index === moving ? 'queued' : 'confirmed',
          }),
        )
        if (parsed === null) {
          throw new Error('the synthetic upload did not parse')
        }
        return parsed
      })
    const raw = (from: number, to: number) =>
      Array.from({ length: to - from }, (_, index) =>
        item({ id: `cccccccc-cccc-4ccc-8ccc-${String(from + index).padStart(12, '0')}`, state: 'confirmed' }),
      )
    const FIRST = 'GET /api/uploads?limit=100'
    const REST = 'GET /api/uploads?limit=100&cursor=c100'
    const fetchMock = stubApi({ [FIRST]: list(raw(0, 100), 'c100', '5'), [REST]: list(raw(100, 150), null, '30') })

    // The moving upload is number 120: the second page is read, and it is answered.
    const far = await pollShown(shown(120), new AbortController().signal)
    expect(calls(fetchMock)).toEqual([FIRST, REST])
    expect(far.kind === 'ok' && far.data.items.length).toBe(150)
    expect(far.kind === 'ok' && far.data.items[120]?.state).toBe('confirmed')
    expect(far.kind === 'ok' && far.data.retryAfter).toBe(30)

    // The moving upload is among the first 100: one request, as before.
    fetchMock.mockClear()
    const near = await pollShown(shown(3), new AbortController().signal)
    expect(calls(fetchMock)).toEqual([FIRST])
    expect(near.kind === 'ok' && near.data.items.length).toBe(100)
  })

  it('a 403 while polling (the grant was taken away) removes the uploads and the form', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    let served = 0
    stubApi(
      routes(UPLOADER, {
        [LIST]: () => {
          served += 1
          return served === 1 ? jsonResponse({ items: [item()], next_cursor: null }) : new Response(null, { status: 403 })
        },
      }),
    )
    open()
    await screen.findByText('في الانتظار')
    await advance(2500)
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك صلاحية رفع العقود.')
    expect(screen.queryByRole('table', { name: 'ملفاتي المرفوعة' })).not.toBeInTheDocument()
    expect(screen.queryByRole('form', { name: 'رفع عقد' })).not.toBeInTheDocument()
  })
})

describe('uploads: parsers', () => {
  it.each([
    ['an unknown kind', { kind: 'copy' }],
    ['an ID that is not a UUID', { id: '9' }],
    ['a contract_id that is not a UUID', { contract_id: 'SYN-1' }],
    ['a missing city', { city: null }],
    ['a state that is not text', { state: 3 }],
    ['a reason that is not text', { reason_code: 7 }],
  ])('refuses %s', (_name, change) => {
    expect(parseUpload(item(change))).toBeNull()
  })

  it('keeps a reason only on a rejection', () => {
    expect(parseUpload(item({ state: 'queued', reason_code: 'damaged' }))?.reasonCode).toBeNull()
    expect(parseUpload(item({ state: 'rejected', reason_code: 'damaged' }))?.reasonCode).toBe('damaged')
  })

  it('reads Retry-After as whole seconds from 1 to 3600 only', () => {
    expect(parseRetryAfter('30')).toBe(30)
    expect(parseRetryAfter(' 3600 ')).toBe(3600)
    expect(parseRetryAfter('0')).toBeNull()
    expect(parseRetryAfter('3601')).toBeNull()
    expect(parseRetryAfter('1.5')).toBeNull()
    expect(parseRetryAfter('Wed, 21 Oct 2026 07:28:00 GMT')).toBeNull()
    expect(parseRetryAfter(null)).toBeNull()
  })
})
