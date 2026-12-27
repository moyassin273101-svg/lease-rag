// Contract terms screen (P-21). Every value is synthetic (CLAUDE.md rule 15).
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import { isHijriDate, parseContractTerms, parseTerms, saveTermsBody } from '../api/admin'
import { calls, empty, json, png, stubApi, stubObjectUrls, urlOf, type Routes } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const QUEUE = 'GET /api/admin/terms?limit=20'
const ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d1e'
const REVIEW_ID = '1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d'
const TERMS = `GET /api/admin/contracts/${ID}/terms`
const REVIEW_TERMS = `GET /api/admin/contracts/${REVIEW_ID}/terms`
const PUT = `PUT /api/admin/contracts/${ID}/terms`
const PUT_REVIEW = `PUT /api/admin/contracts/${REVIEW_ID}/terms`
const IMAGE = (id: string, n: number) => `GET /api/contracts/${id}/pages/${String(n)}/image`

const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const ADMIN = { display_name: 'مسؤول تجريبي', cities: [], permissions: ['contract:confirm_terms'] }

const QUEUE_BODY = {
  items: [
    { id: ID, contract_number: 'SYN-5001', city: RIYADH, state: 'unconfirmed' },
    { id: REVIEW_ID, contract_number: 'SYN-5002', city: RIYADH, state: 'needs_review' },
  ],
  next_cursor: null,
}

const reading = (value: string, n: number) => ({ value, page: n, confidence: 0.8 })
const NO_READINGS = { start_date: null, end_date: null, annual_rent: null, start_hijri: null, end_hijri: null }

// Opaque, 32 characters; sent back unchanged.
const V1 = 'v1v1v1v1v1v1v1v1v1v1v1v1v1v1v1v1'
const V2 = 'v2v2v2v2v2v2v2v2v2v2v2v2v2v2v2v2'
const VR = 'vrvrvrvrvrvrvrvrvrvrvrvrvrvrvrvr'

const UNCONFIRMED = {
  version: V1,
  contract_number: 'SYN-5001',
  confirmed: null,
  confirmed_at: null,
  needs_review: false,
  readings: {
    ...NO_READINGS,
    start_date: reading('2025-01-01', 1),
    end_date: reading('2025-12-31', 1),
    annual_rent: reading('48000', 2),
  },
}

const CONFIRMED_TERMS = {
  start_date: '2024-03-01',
  end_date: null,
  annual_rent: 60000,
  start_hijri: null,
  end_hijri: null,
  end_not_stated: true,
  rent_not_stated: false,
}

const NEEDS_REVIEW = {
  version: VR,
  contract_number: 'SYN-5002',
  confirmed: CONFIRMED_TERMS,
  confirmed_at: '2026-11-01T09:00:00Z',
  needs_review: true,
  readings: { ...NO_READINGS, annual_rent: reading('62000', 3) },
}

function routes(extra: Routes = {}): Routes {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json(ADMIN),
    [QUEUE]: json(QUEUE_BODY),
    [TERMS]: json(UNCONFIRMED),
    [REVIEW_TERMS]: json(NEEDS_REVIEW),
    [IMAGE(ID, 1)]: png(),
    [IMAGE(ID, 2)]: png(),
    [IMAGE(ID, 3)]: json({ error: { code: 'not_found', message: 'Not found', request_id: 'r1' } }, 404),
    [IMAGE(REVIEW_ID, 3)]: png(),
    ...extra,
  }
}

function bodyOf(fetchMock: ReturnType<typeof stubApi>, key: string): unknown {
  const call = fetchMock.mock.calls.find(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === key)
  const body = call?.[1]?.body
  return typeof body === 'string' ? (JSON.parse(body) as unknown) : undefined
}

async function openContract(number: string) {
  window.history.replaceState(null, '', '/admin/terms')
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: `مراجعة شروط العقد ${number}` }))
  return screen.findByRole('heading', { name: new RegExp(`شروط العقد ${number}`) })
}

beforeEach(() => {
  // jsdom has no object URLs; every test that opens a contract shows a page picture.
  stubObjectUrls()
})

afterEach(() => {
  cleanup()
})

describe('terms queue and permission', () => {
  it('lists contracts waiting for confirmation or «يحتاج مراجعة»', async () => {
    stubApi(routes())
    window.history.replaceState(null, '', '/admin/terms')
    render(<App />)
    const table = await screen.findByRole('table', { name: 'العقود بانتظار تأكيد الشروط' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('SYN-5001')
    expect(rows[0]).toHaveTextContent('بانتظار التأكيد')
    expect(rows[1]).toHaveTextContent('يحتاج مراجعة')
    expect(screen.getByRole('link', { name: 'تأكيد التواريخ والأجرة' })).toBeInTheDocument()
  })

  it('shows neither the tab nor the screen without contract:confirm_terms', async () => {
    const fetchMock = stubApi({
      [LIVE]: json({ status: 'ok' }),
      [ME]: json({ ...ADMIN, permissions: ['city:manage'] }),
      'GET /api/admin/cities': json({ items: [] }),
    })
    window.history.replaceState(null, '', '/admin/terms')
    render(<App />)
    expect(await screen.findByText(/لا تملك صلاحية/)).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'تأكيد التواريخ والأجرة' })).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(QUEUE)
  })
})

describe('terms editor', () => {
  it('opens a contract from a link (?contract=), also a confirmed one, and saves with its number', async () => {
    const fetchMock = stubApi(routes({ [PUT_REVIEW]: empty(204) }))
    window.history.replaceState(null, '', `/admin/terms?contract=${REVIEW_ID}`)
    render(<App />)
    expect(await screen.findByRole('heading', { name: /شروط العقد SYN-5002/ })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5002.')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(PUT_REVIEW)
    expect(window.location.search).toBe('')
  })

  it('ignores a malformed contract link', async () => {
    const fetchMock = stubApi(routes())
    window.history.replaceState(null, '', '/admin/terms?contract=not-an-id')
    render(<App />)
    await screen.findByRole('table', { name: 'العقود بانتظار تأكيد الشروط' })
    expect(screen.queryByRole('heading', { name: /شروط العقد/ })).not.toBeInTheDocument()
    expect(calls(fetchMock).some((call) => call.includes('not-an-id'))).toBe(false)
  })

  it('prefills from the readings and opens the picture of the first reading\'s page, only that page', async () => {
    const urls = stubObjectUrls()
    const fetchMock = stubApi(routes())
    await openContract('SYN-5001')
    expect(screen.getByLabelText('تاريخ البداية (ميلادي)')).toHaveValue('2025-01-01')
    expect(screen.getByLabelText('تاريخ النهاية (ميلادي)')).toHaveValue('2025-12-31')
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveValue('48000')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    const image = await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(image).toHaveAttribute('src', urls.made[0])
    expect(panel).not.toHaveTextContent('غير متاحة بعد')
    expect(calls(fetchMock).filter((call) => call.includes('/pages/'))).toEqual([IMAGE(ID, 1)])
  })

  it('previous and next fetch only the page shown and revoke the URL of the page left; closing revokes the last', async () => {
    const urls = stubObjectUrls()
    const fetchMock = stubApi(routes())
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(within(panel).getByRole('button', { name: 'الصفحة السابقة' })).toBeDisabled()
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    await within(panel).findByRole('img', { name: 'صورة الصفحة ٢ من العقد' })
    expect(urls.revoked).toEqual([urls.made[0]])
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة السابقة' }))
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(urls.revoked).toEqual([urls.made[0], urls.made[1]])
    expect(calls(fetchMock).filter((call) => call.includes('/pages/'))).toEqual([IMAGE(ID, 1), IMAGE(ID, 2), IMAGE(ID, 1)])
    fireEvent.click(screen.getByRole('button', { name: 'إغلاق' }))
    expect(urls.revoked).toEqual(urls.made)
  })

  it('coming back to a page before the one between arrived shows no revoked picture (1, 2, 1)', async () => {
    const urls = stubObjectUrls()
    let servedFirst = 0
    let releaseSecond: (() => void) | undefined
    stubApi(
      routes({
        [IMAGE(ID, 1)]: () => {
          servedFirst += 1
          if (servedFirst === 1) {
            return png()()
          }
          return new Promise<Response>((resolve) => {
            releaseSecond = () => {
              resolve(png()())
            }
          })
        },
        // Page 2 never answers: the user leaves it first.
        [IMAGE(ID, 2)]: () => new Promise<Response>(() => {}),
      }),
    )
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة السابقة' }))
    // The first picture's URL is revoked; until the new answer arrives the panel is loading.
    expect(urls.revoked).toEqual([urls.made[0]])
    expect(within(panel).queryByRole('img')).not.toBeInTheDocument()
    expect(within(panel).getByText('جارٍ تحميل صورة الصفحة…')).toBeInTheDocument()
    expect(releaseSecond).toBeDefined()
    releaseSecond?.()
    const image = await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(image).toHaveAttribute('src', urls.made[1])
  })

  it('a 404 says there is no picture of the page, and never shows text in its place', async () => {
    stubObjectUrls()
    stubApi(routes())
    await openContract('SYN-5002')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ٣ من العقد' })
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة السابقة' }))
    // REVIEW_ID page 2 has no route: an error, not a picture.
    expect(await within(panel).findByText('تعذّر تحميل صورة الصفحة.')).toBeInTheDocument()
    expect(within(panel).queryByRole('img')).not.toBeInTheDocument()
  })

  it('a reading\'s button opens its page; a missing page says «لا توجد صورة لهذه الصفحة»', async () => {
    stubObjectUrls()
    const fetchMock = stubApi(
      routes({ [TERMS]: json({ ...UNCONFIRMED, readings: { ...UNCONFIRMED.readings, annual_rent: reading('48000', 3) } }) }),
    )
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    fireEvent.click(screen.getByRole('button', { name: 'اعرض الصفحة ٣ لقيمة الأجرة السنوية (ريال)' }))
    expect(await within(panel).findByText('لا توجد صورة لهذه الصفحة')).toBeInTheDocument()
    expect(within(panel).queryByRole('img')).not.toBeInTheDocument()
    expect(panel).not.toHaveTextContent('48000')
    expect(calls(fetchMock)).toContain(IMAGE(ID, 3))
  })

  it('zoom enlarges the picture and stops at its limits', async () => {
    stubObjectUrls()
    stubApi(routes())
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    const image = await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    expect(within(panel).getByRole('button', { name: 'تصغير' })).toBeDisabled()
    fireEvent.click(within(panel).getByRole('button', { name: 'تكبير' }))
    expect(image.style.inlineSize).toBe('150%')
    fireEvent.click(within(panel).getByRole('button', { name: 'تكبير' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'تكبير' }))
    expect(within(panel).getByRole('button', { name: 'تكبير' })).toBeDisabled()
    expect(image.style.inlineSize).toBe('300%')
  })

  it('409 no_page_images says the pages are not ready and reloads nothing', async () => {
    stubObjectUrls()
    const fetchMock = stubApi(
      routes({ [PUT]: json({ error: { code: 'no_page_images', message: 'x', request_id: 'r2' } }, 409) }),
    )
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('صور صفحات هذا العقد غير جاهزة بعد')
    expect(screen.queryByText(/تغيّر هذا العقد منذ فتحه/)).not.toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === TERMS)).toHaveLength(1)
    expect(calls(fetchMock).filter((call) => call === PUT)).toHaveLength(1)
  })

  it('first confirmation sends exactly the terms object, without a reason', async () => {
    const fetchMock = stubApi(routes({ [PUT]: empty(204) }))
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5001.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PUT)).toEqual({
      terms: {
        start_date: '2025-01-01',
        end_date: '2025-12-31',
        annual_rent: 48000,
        start_hijri: null,
        end_hijri: null,
        end_not_stated: false,
        rent_not_stated: false,
      },
      version: V1,
    })
  })

  it('never sends an empty end date or rent: it must be a value or «غير مذكور في العقد»', async () => {
    const fetchMock = stubApi(routes({ [PUT]: empty(204) }))
    await openContract('SYN-5001')
    fireEvent.change(screen.getByLabelText('تاريخ النهاية (ميلادي)'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('الأجرة السنوية (ريال)'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(/أدخل تاريخ النهاية/)).toBeInTheDocument()
    expect(screen.getByText(/أدخل الأجرة السنوية/)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(PUT)

    fireEvent.click(screen.getByLabelText('تاريخ النهاية غير مذكور في العقد'))
    fireEvent.click(screen.getByLabelText('الأجرة السنوية غير مذكور في العقد'))
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5001.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PUT)).toMatchObject({
      terms: { end_date: null, end_not_stated: true, annual_rent: null, rent_not_stated: true },
    })
  })

  it.each([
    ['a date that does not exist', 'تاريخ البداية (ميلادي)', '2025-02-30', /أدخل تاريخ البداية/],
    ['a rent with three decimals', 'الأجرة السنوية (ريال)', '100.123', /أدخل الأجرة السنوية/],
    ['a malformed Hijri date', 'تاريخ البداية (هجري، اختياري)', '1446-13-01', /التاريخ الهجري/],
  ])('refuses %s before any request', async (_name, label, value, message) => {
    const fetchMock = stubApi(routes())
    await openContract('SYN-5001')
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(PUT)
  })

  it('a confirmed contract shows «يحتاج مراجعة»; changing a value needs a reason of 3 to 300 characters', async () => {
    const fetchMock = stubApi(routes({ [PUT_REVIEW]: empty(204) }))
    await openContract('SYN-5002')
    expect(screen.getByText(/يحتاج مراجعة: قراءة أحدث/)).toHaveAttribute('role', 'note')
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveValue('60000')
    expect(screen.getByLabelText('تاريخ النهاية غير مذكور في العقد')).toBeChecked()

    fireEvent.change(screen.getByLabelText('الأجرة السنوية (ريال)'), { target: { value: '62000' } })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText(/يحتاج سببًا من/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText(/سبب التعديل/), { target: { value: 'ab' } })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText(/يحتاج سببًا من/)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(PUT_REVIEW)

    fireEvent.change(screen.getByLabelText(/سبب التعديل/), { target: { value: 'الأجرة في الملحق' } })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5002.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PUT_REVIEW)).toEqual({
      terms: { ...CONFIRMED_TERMS, annual_rent: 62000 },
      reason: 'الأجرة في الملحق',
      version: VR,
    })
  })

  it('keeping the confirmed values after a review needs no reason', async () => {
    const fetchMock = stubApi(routes({ [PUT_REVIEW]: empty(204) }))
    await openContract('SYN-5002')
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5002.')).toBeInTheDocument()
    expect(bodyOf(fetchMock, PUT_REVIEW)).toEqual({ terms: CONFIRMED_TERMS, version: VR })
  })

  it('on 409 says the contract changed, reloads the values, and never resends', async () => {
    let served = 0
    const fresh = { ...UNCONFIRMED, version: V2, readings: { ...UNCONFIRMED.readings, annual_rent: reading('50000', 2) } }
    const fetchMock = stubApi(
      routes({
        [TERMS]: () => {
          served += 1
          return new Response(JSON.stringify(served === 1 ? UNCONFIRMED : fresh), { status: 200 })
        },
        [PUT]: empty(409),
      }),
    )
    await openContract('SYN-5001')
    fireEvent.change(screen.getByLabelText('الأجرة السنوية (ريال)'), { target: { value: '49000' } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(/تغيّر هذا العقد منذ فتحه/)).toBeInTheDocument()
    expect(await screen.findByDisplayValue('50000')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === PUT)).toHaveLength(1)
    expect(calls(fetchMock).filter((call) => call === TERMS)).toHaveLength(2)
    expect(bodyOf(fetchMock, PUT)).toMatchObject({ version: V1 })
  })

  it('after a 409 the next save sends the new version, only when the administrator saves again', async () => {
    let served = 0
    let puts = 0
    const fetchMock = stubApi(
      routes({
        [TERMS]: () => {
          served += 1
          return new Response(JSON.stringify(served === 1 ? UNCONFIRMED : { ...UNCONFIRMED, version: V2 }), {
            status: 200,
          })
        },
        [PUT]: () => {
          puts += 1
          return new Response(null, { status: puts === 1 ? 409 : 204 })
        },
      }),
    )
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(/تغيّر هذا العقد منذ فتحه/)).toBeInTheDocument()
    await screen.findByRole('button', { name: 'تأكيد الشروط' })
    expect(puts).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5001.')).toBeInTheDocument()
    const bodies = fetchMock.mock.calls
      .filter(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === PUT)
      .map(([, init]) => JSON.parse(init?.body as string) as { version: string })
    expect(bodies.map((body) => body.version)).toEqual([V1, V2])
  })

  it.each([
    [403, /لا تملك صلاحية تأكيد/],
    [404, /العقد غير موجود/],
    [422, /رفض الخادم القيم/],
  ])('shows a neutral message for %s', async (status, message) => {
    stubApi(routes({ [PUT]: empty(status) }))
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(message)).toBeInTheDocument()
  })
})

describe('field codes of a 422 (P-23)', () => {
  const refusal = (...details: unknown[]) =>
    json({ error: { code: 'validation_error', message: 'SECRET-DETAIL', details } }, 422)

  it('puts each message beside its field and never repeats the input or the server text', async () => {
    stubApi(
      routes({
        [PUT]: refusal(
          { field: 'start_date', loc: ['body', 'terms', 'start_date'], type: 'date_parsing', input: 'SECRET-INPUT' },
          { field: 'annual_rent' },
          { field: 'end_hijri' },
        ),
      }),
    )
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('رفض الخادم بعض القيم. راجع الحقول المشار إليها.')
    const start = screen.getByLabelText('تاريخ البداية (ميلادي)')
    expect(start).toHaveAttribute('aria-invalid', 'true')
    expect(start).toHaveAccessibleDescription(/رفض الخادم تاريخ البداية/)
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveAccessibleDescription(/رفض الخادم الأجرة السنوية/)
    expect(screen.getByLabelText('تاريخ النهاية (هجري، اختياري)')).toHaveAccessibleDescription(
      /رفض الخادم تاريخ النهاية الهجري/,
    )
    // A field the server did not name stays clean.
    expect(screen.getByLabelText('تاريخ النهاية (ميلادي)')).toHaveAttribute('aria-invalid', 'false')
    expect(document.body).not.toHaveTextContent(/SECRET|date_parsing|start_date/)
  })

  it('the marks «غير مذكور في العقد» report beside the end date and the rent', async () => {
    stubApi(routes({ [PUT]: refusal({ field: 'end_not_stated' }, { field: 'rent_not_stated' }) }))
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    await screen.findByRole('alert')
    expect(screen.getByLabelText('تاريخ النهاية (ميلادي)')).toHaveAccessibleDescription(/رفض الخادم تاريخ النهاية/)
    expect(screen.getByLabelText('الأجرة السنوية (ريال)')).toHaveAccessibleDescription(/رفض الخادم الأجرة السنوية/)
  })

  it('`reason` says a changed value needs a reason, beside the reason field', async () => {
    stubApi(routes({ [PUT_REVIEW]: refusal({ field: 'reason' }) }))
    await openContract('SYN-5002')
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    await screen.findByRole('alert')
    const reason = screen.getByLabelText(/سبب التعديل/)
    expect(reason).toHaveAttribute('aria-invalid', 'true')
    expect(reason).toHaveAccessibleDescription(/تغيير قيمة مؤكدة يحتاج سببًا/)
  })

  it.each([
    ['version', [{ field: 'version' }]],
    ['the object as a whole', [{ field: 'terms' }]],
    ['a code outside the list', [{ field: 'something_new' }]],
    ['a field that is not a code', [{ field: 'Start Date <b>' }, { field: 7 }, 'start_date']],
    ['a field this form does not show', [{ field: 'reason' }, { field: 'showroom_name' }]],
    ['a known field beside one with no place', [{ field: 'start_date' }, { field: 'terms' }]],
    ['no details', []],
  ])('keeps the general message for %s', async (_name, details) => {
    stubApi(routes({ [PUT]: refusal(...details) }))
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByRole('alert')).toHaveTextContent(/رفض الخادم القيم: تحقق من الحقول/)
    expect(document.body).not.toHaveTextContent(/something_new|Start Date|SECRET/)
  })

  it('a field message is gone once the next save is accepted', async () => {
    let puts = 0
    stubApi(
      routes({
        [PUT]: () => {
          puts += 1
          return puts === 1 ? refusal({ field: 'start_date' })() : new Response(null, { status: 204 })
        },
      }),
    )
    await openContract('SYN-5001')
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    await screen.findByText(/رفض الخادم تاريخ البداية/)
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText('حُفظت شروط العقد SYN-5001.')).toBeInTheDocument()
    expect(screen.queryByText(/رفض الخادم/)).not.toBeInTheDocument()
  })
})

describe('page picture retry (P-23)', () => {
  const RETRY = 'إعادة المحاولة'

  it.each([
    ['a failed load', 500, 'تعذّر تحميل صورة الصفحة.'],
    ['a limited load', 429, 'طلبات كثيرة، انتظر قليلًا ثم أعد المحاولة.'],
  ])('after %s a button asks for the same page again, once per press', async (_name, status, text) => {
    let asked = 0
    const fetchMock = stubApi(
      routes({
        [IMAGE(ID, 1)]: () => {
          asked += 1
          return asked === 1 ? new Response(null, { status }) : png()()
        },
      }),
    )
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    expect(await within(panel).findByText(text)).toBeInTheDocument()
    // Nothing is asked again until the button is pressed.
    expect(calls(fetchMock).filter((call) => call === IMAGE(ID, 1))).toHaveLength(1)
    fireEvent.click(within(panel).getByRole('button', { name: RETRY }))
    expect(await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === IMAGE(ID, 1))).toHaveLength(2)
    expect(within(panel).queryByRole('button', { name: RETRY })).not.toBeInTheDocument()
    // Focus stays inside the panel when the button leaves.
    expect(within(panel).getByRole('region', { name: 'عرض الصفحة' })).toHaveFocus()
  })

  it('a retry that fails again offers the button again', async () => {
    stubApi(routes({ [IMAGE(ID, 1)]: empty(500) }))
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    fireEvent.click(await within(panel).findByRole('button', { name: RETRY }))
    expect(await within(panel).findByRole('button', { name: RETRY })).toBeInTheDocument()
    expect(within(panel).queryByRole('img')).not.toBeInTheDocument()
  })

  it('a missing picture (404) offers no retry', async () => {
    stubApi(routes())
    await openContract('SYN-5001')
    const panel = screen.getByRole('complementary', { name: 'صفحات العقد' })
    await within(panel).findByRole('img', { name: 'صورة الصفحة ١ من العقد' })
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'الصفحة التالية' }))
    expect(await within(panel).findByText('لا توجد صورة لهذه الصفحة')).toBeInTheDocument()
    expect(within(panel).queryByRole('button', { name: RETRY })).not.toBeInTheDocument()
  })
})

describe('terms parsers', () => {
  it('accepts Hijri years 1300 to 1599 only, as the server does', () => {
    expect(isHijriDate('1446-07-01')).toBe(true)
    expect(isHijriDate('1299-01-01')).toBe(false)
    expect(isHijriDate('1600-01-01')).toBe(false)
  })

  it.each([
    ['null end without its mark', { ...CONFIRMED_TERMS, end_not_stated: false }],
    ['a value with its mark', { ...CONFIRMED_TERMS, end_date: '2025-01-01' }],
    ['a rent with three decimals', { ...CONFIRMED_TERMS, annual_rent: 1.005 }],
    ['a negative rent', { ...CONFIRMED_TERMS, annual_rent: -1 }],
    ['a missing mark', { ...CONFIRMED_TERMS, rent_not_stated: undefined }],
    ['an impossible date', { ...CONFIRMED_TERMS, start_date: '2025-02-29' }],
  ])('refuses terms with %s', (_name, value) => {
    expect(parseTerms(value)).toBeNull()
  })

  it('refuses readings with a missing key or a bad page', () => {
    const missing: Record<string, unknown> = { ...UNCONFIRMED.readings }
    delete missing['end_hijri']
    expect(parseContractTerms({ ...UNCONFIRMED, readings: missing })).toBeNull()
    expect(
      parseContractTerms({ ...UNCONFIRMED, readings: { ...UNCONFIRMED.readings, start_date: reading('x', 0) } }),
    ).toBeNull()
    expect(parseContractTerms(UNCONFIRMED)).not.toBeNull()
  })

  it.each([
    ['missing', undefined],
    ['not a string', 123],
    ['too short', 'abc'],
  ])('refuses terms whose version is %s', (_name, version) => {
    expect(parseContractTerms({ ...UNCONFIRMED, version })).toBeNull()
  })

  it('sends reason only when given', () => {
    const terms = parseTerms(CONFIRMED_TERMS)
    if (terms === null) throw new Error('terms')
    expect(saveTermsBody(terms, null, V1)).toEqual({ terms: CONFIRMED_TERMS, version: V1 })
    expect(saveTermsBody(terms, 'سبب', V1)).toEqual({ terms: CONFIRMED_TERMS, reason: 'سبب', version: V1 })
  })
})

describe('showroom name (P-22)', () => {
  const SHOWROOM = 'اسم المعرض'

  it('works without the showroom key: no field, and the body has no showroom_name', async () => {
    const fetchMock = stubApi(routes({ [PUT]: empty(204) }))
    await openContract('SYN-5001')
    expect(screen.queryByLabelText(SHOWROOM)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    await screen.findByText('حُفظت شروط العقد SYN-5001.')
    expect(bodyOf(fetchMock, PUT)).not.toHaveProperty('terms.showroom_name')
  })

  it('prefills the suggestion, labels it «مقترح من اسم الملف», and always sends showroom_name', async () => {
    const fetchMock = stubApi(
      routes({
        [TERMS]: json({ ...UNCONFIRMED, showroom: { name: null, suggested: 'معرض العليا التجريبي' } }),
        [PUT]: empty(204),
      }),
    )
    await openContract('SYN-5001')
    const field = screen.getByLabelText(SHOWROOM)
    expect(field).toHaveValue('معرض العليا التجريبي')
    expect(field).toHaveAccessibleDescription(/مقترح من اسم الملف: معرض العليا التجريبي/)
    fireEvent.change(field, { target: { value: '  معرض   العليا  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    await screen.findByText('حُفظت شروط العقد SYN-5001.')
    expect(bodyOf(fetchMock, PUT)).toHaveProperty('terms.showroom_name', 'معرض العليا')
  })

  it('sends null only when the administrator empties the field, and a name change needs no reason', async () => {
    const fetchMock = stubApi(
      routes({
        [REVIEW_TERMS]: json({ ...NEEDS_REVIEW, showroom: { name: 'معرض تجريبي', suggested: null } }),
        [PUT_REVIEW]: empty(204),
      }),
    )
    await openContract('SYN-5002')
    expect(screen.getByLabelText(SHOWROOM)).toHaveValue('معرض تجريبي')
    fireEvent.change(screen.getByLabelText(SHOWROOM), { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    await screen.findByText('حُفظت شروط العقد SYN-5002.')
    expect(bodyOf(fetchMock, PUT_REVIEW)).toEqual({
      terms: { ...CONFIRMED_TERMS, showroom_name: null },
      version: VR,
    })
  })

  it('on «يحتاج مراجعة» shows the confirmed name beside the new suggestion', async () => {
    stubApi(
      routes({
        [REVIEW_TERMS]: json({ ...NEEDS_REVIEW, showroom: { name: 'معرض قديم', suggested: 'معرض جديد' } }),
      }),
    )
    await openContract('SYN-5002')
    const field = screen.getByLabelText(SHOWROOM)
    expect(field).toHaveValue('معرض قديم')
    expect(field).toHaveAccessibleDescription('الاسم المؤكد: معرض قديم · مقترح من اسم الملف الجديد: معرض جديد')
  })

  it('refuses a line break or a path separator before sending', async () => {
    const fetchMock = stubApi(
      routes({ [TERMS]: json({ ...UNCONFIRMED, showroom: { name: null, suggested: null } }) }),
    )
    await openContract('SYN-5001')
    fireEvent.change(screen.getByLabelText(SHOWROOM), { target: { value: 'معرض/أ' } })
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد الشروط' }))
    expect(await screen.findByText(/اسم المعرض فيه حرف غير مسموح/)).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(PUT)
  })

  it('rejects a malformed showroom object', () => {
    expect(parseContractTerms({ ...UNCONFIRMED, showroom: { name: 5, suggested: null } })).toBeNull()
    expect(parseContractTerms({ ...UNCONFIRMED, showroom: null })).toBeNull()
    expect(parseContractTerms(UNCONFIRMED)?.showroom).toBeNull()
  })
})
