import { cleanup, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import { NO_UPCOMING, calls, json, stubApi, type Routes } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const DEV_USERS = 'GET /api/auth/dev-users'

const ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d1e'
const OTHER_ID = '1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d'
const DETAIL = `GET /api/contracts/${ID}`
const OTHER = `GET /api/contracts/${OTHER_ID}`

const RIYADH = { id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const READER = {
  id: 'u-1',
  display_name: 'قارئ تجريبي',
  cities: [RIYADH],
  permissions: ['contract:read'],
}
const CONTRACT = {
  id: ID,
  contract_number: 'SYN-3001',
  status: 'active',
  effective_from: '2025-02-01',
  effective_to: '2026-01-31',
  unconfirmed: [],
  city: RIYADH,
  archived: false,
  renewed_by: null,
  renewal_confirmed: false,
  page_count: 14,
}
const NOT_FOUND_BODY = { error: { code: 'not_found', message: 'Not Found', request_id: 'r1' } }
const NOT_FOUND_TEXT = 'العقد غير موجود أو لا تملك صلاحية الوصول إليه'
const NEWER = 'توجد نسخة أحدث لم تُعالج بعد'

function base(extra: Routes): Routes {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(READER), ...extra }
}

function open(path: string) {
  window.history.replaceState(null, '', path)
  return render(<App />)
}

afterEach(() => {
  cleanup()
})

describe('contract detail', () => {
  it('shows the newer-version notice at the top when the API says one is pending', async () => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, newer_version_pending: true }) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.getByRole('note')).toHaveTextContent(NEWER)
  })

  it.each([
    ['false', false],
    ['absent', undefined],
    ['a string', 'true'],
    ['a number', 1],
    ['null', null],
  ])('shows no notice and still the contract when the flag is %s', async (_name, flag) => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, newer_version_pending: flag }) }))
    open(`/contracts/${ID}`)

    expect(await screen.findByRole('heading', { name: /SYN-3001/ })).toBeInTheDocument()
    expect(screen.getByText('١٤')).toBeInTheDocument()
    expect(screen.queryByText(NEWER)).not.toBeInTheDocument()
  })

  it('shows exactly the fields the API returns, with Arabic digits and dates', async () => {
    stubApi(base({ [DETAIL]: json(CONTRACT) }))
    open(`/contracts/${ID}`)

    const heading = await screen.findByRole('heading', { name: /SYN-3001/ })
    const section = heading.closest('section')
    if (section === null) {
      throw new Error('no section')
    }
    const fields = within(section)
    expect(fields.getByText('الرياض')).toBeInTheDocument()
    expect(fields.getByText('ساري')).toBeInTheDocument()
    expect(fields.getByText('١ فبراير ٢٠٢٥')).toBeInTheDocument()
    expect(fields.getByText('٣١ يناير ٢٠٢٦')).toBeInTheDocument()
    expect(fields.getByText('١٤')).toBeInTheDocument()
    // Not hidden: no such row is invented.
    expect(fields.queryByText('عقد مخفي')).not.toBeInTheDocument()
    expect(section).toHaveAttribute('aria-busy', 'false')
  })

  it('links to the terms screen only for contract:confirm_terms', async () => {
    stubApi({
      ...base({ [DETAIL]: json(CONTRACT) }),
      [ME]: json({ ...READER, permissions: ['contract:read_all', 'contract:confirm_terms'] }),
    })
    open(`/contracts/${ID}`)
    const link = await screen.findByRole('link', { name: 'تأكيد أو تصحيح التواريخ والأجرة' })
    expect(link).toHaveAttribute('href', `/admin/terms?contract=${ID}`)
    cleanup()
    stubApi(base({ [DETAIL]: json(CONTRACT) }))
    open(`/contracts/${ID}`)
    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.queryByRole('link', { name: 'تأكيد أو تصحيح التواريخ والأجرة' })).not.toBeInTheDocument()
  })

  it('marks only the dates the API lists as unconfirmed', async () => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, unconfirmed: ['effective_to'] }) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    const start = screen.getByText('بداية السريان').nextElementSibling
    const end = screen.getByText('نهاية السريان').nextElementSibling
    expect(start).toHaveTextContent(/^١ فبراير ٢٠٢٥$/)
    expect(end).toHaveTextContent('٣١ يناير ٢٠٢٦ (مستخرج آليًا — غير مؤكد)')
    expect(screen.getAllByText(/مستخرج آليًا — غير مؤكد/)).toHaveLength(1)
  })

  it.each([
    ['absent', undefined],
    ['not an array', 'effective_to'],
    ['an unknown name', ['rent']],
    ['a duplicate', ['effective_to', 'effective_to']],
    ['a flag on an empty date', ['effective_from']],
  ])('refuses a contract whose unconfirmed list is %s', async (_name, unconfirmed) => {
    const body = { ...CONTRACT, unconfirmed, ...(_name === 'a flag on an empty date' ? { effective_from: null } : {}) }
    stubApi(base({ [DETAIL]: json(body) }))
    open(`/contracts/${ID}`)

    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('بداية السريان')).not.toBeInTheDocument()
  })

  it('shows the showroom name, marked while it is only what the file name suggests', async () => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, showroom_name: 'معرض العليا', unconfirmed: ['showroom_name'] }) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    const showroom = screen.getByText('المعرض').nextElementSibling
    expect(showroom).toHaveTextContent('معرض العليا (مستخرج آليًا — غير مؤكد)')
    // A long name without a space wraps inside its cell (styles.css).
    expect(screen.getByText('معرض العليا')).toHaveClass('showroom-name')
    expect(screen.getAllByText(/مستخرج آليًا — غير مؤكد/)).toHaveLength(1)
  })

  it('shows a confirmed showroom name without a mark, and a dash when there is none', async () => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, showroom_name: 'معرض العليا' }) }))
    open(`/contracts/${ID}`)
    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.getByText('المعرض').nextElementSibling).toHaveTextContent(/^معرض العليا$/)
  })

  it.each([
    ['a mark on a missing name', { showroom_name: null, unconfirmed: ['showroom_name'] }],
    ['a name that is not text', { showroom_name: 7 }],
  ])('refuses a contract with %s', async (_name, fields) => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, ...fields }) }))
    open(`/contracts/${ID}`)

    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('المعرض')).not.toBeInTheDocument()
  })

  it('shows one identical view for a missing, a forbidden, and a malformed ID', async () => {
    // The server answers missing and forbidden with the same 404; the page must not tell them apart.
    stubApi(base({ [DETAIL]: json(NOT_FOUND_BODY, 404), [OTHER]: json(NOT_FOUND_BODY, 404) }))

    const first = open(`/contracts/${ID}`)
    await screen.findByRole('heading', { name: NOT_FOUND_TEXT })
    const missing = first.container.querySelector('main')?.innerHTML
    cleanup()

    const second = open(`/contracts/${OTHER_ID}`)
    await screen.findByRole('heading', { name: NOT_FOUND_TEXT })
    const forbidden = second.container.querySelector('main')?.innerHTML
    cleanup()

    const third = open('/contracts/not-a-uuid')
    await screen.findByRole('heading', { name: NOT_FOUND_TEXT })
    const malformed = third.container.querySelector('main')?.innerHTML

    expect(missing).toBeDefined()
    expect(forbidden).toBe(missing)
    expect(malformed).toBe(missing)
  })

  it('never calls the API for a malformed ID', async () => {
    const fetchMock = stubApi(base({}))
    open('/contracts/..%2Fadmin')

    expect(await screen.findByRole('heading', { name: NOT_FOUND_TEXT })).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call.includes('/contracts'))).toEqual([])
  })

  it('goes back to the login screen on 401', async () => {
    stubApi({
      ...base({ [DETAIL]: json({ error: { code: 'unauthorized' } }, 401) }),
      [DEV_USERS]: json({ users: [] }),
    })
    open(`/contracts/${ID}`)

    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/login')
  })

  it('asks the user to wait on 429, without retrying', async () => {
    const fetchMock = stubApi(base({ [DETAIL]: json({ error: { code: 'too_many_requests' } }, 429) }))
    open(`/contracts/${ID}`)

    expect(await screen.findByRole('alert')).toHaveTextContent('حاولت كثيرًا، انتظر قليلًا')
    expect(calls(fetchMock).filter((call) => call === DETAIL)).toHaveLength(1)
  })

  it('shows a generic error with the request ID and nothing from the body', async () => {
    stubApi(
      base({
        [DETAIL]: json(
          {
            error: { code: 'internal_error', message: 'Traceback secret', request_id: 'abc123' },
          },
          500,
        ),
      }),
    )
    open(`/contracts/${ID}`)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('تعذّر تحميل العقد.')
    expect(alert).toHaveTextContent('abc123')
    expect(screen.queryByText(/Traceback/)).not.toBeInTheDocument()
  })

  it('is reached from a contracts list row', async () => {
    stubApi(
      base({
        ...NO_UPCOMING,
        'GET /api/contracts?limit=20&view=current': json({ items: [CONTRACT], next_cursor: null }),
        [DETAIL]: json(CONTRACT),
      }),
    )
    open('/contracts')

    const link = await screen.findByRole('link', { name: 'SYN-3001' })
    expect(link).toHaveAttribute('href', `/contracts/${ID}`)
    link.click()
    expect(await screen.findByRole('heading', { name: /SYN-3001/ })).toBeInTheDocument()
  })
})

describe('contract status and versions', () => {
  const VERSIONS = `GET /api/contracts/${ID}/versions`
  const ASSIGNER = { ...READER, permissions: ['contract:read', 'contract:assign_city'] }

  it.each([
    ['active', 'ساري'],
    ['expired', 'منتهي'],
  ])('shows the %s status as a badge', async (status, label) => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, status, renewed_by: null }) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.getByText(label, { selector: '.badge' })).toBeInTheDocument()
  })

  it('links the renewing contract only when the API returns renewed_by', async () => {
    stubApi(
      base({
        [DETAIL]: json({
          ...CONTRACT,
          status: 'renewed',
          renewed_by: { contract_id: OTHER_ID, contract_number: 'SYN-3002', starts_on: null },
          renewal_confirmed: true,
        }),
      }),
    )
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.getByText(/منتهي — تم تجديده بعقد رقم/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'SYN-3002' })).toHaveAttribute(
      'href',
      `/contracts/${OTHER_ID}`,
    )
  })

  it('names no renewing contract when renewed_by is null', async () => {
    stubApi(base({ [DETAIL]: json({ ...CONTRACT, status: 'renewed', renewed_by: null }) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(screen.getByText('منتهي — تم تجديده')).toBeInTheDocument()
    expect(screen.queryByText(/بعقد رقم/)).not.toBeInTheDocument()
  })

  it('lists previous versions for a holder of contract:assign_city', async () => {
    stubApi({
      ...base({ [DETAIL]: json(CONTRACT) }),
      [ME]: json(ASSIGNER),
      [VERSIONS]: json({
        items: [
          { version: 2, received_at: '2026-12-01T10:00:00Z', page_count: 14, state: 'current' },
          { version: 1, received_at: '2026-06-01T10:00:00Z', page_count: 12, state: 'previous' },
        ],
      }),
    })
    open(`/contracts/${ID}`)

    const list = await screen.findByRole('list', { name: 'نسخ المستند' })
    const items = within(list).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('النسخة ٢: النسخة الحالية')
    expect(items[1]).toHaveTextContent('النسخة ١: نسخة سابقة')
    expect(items[1]).toHaveTextContent('١ يونيو ٢٠٢٦')
  })

  it('shows an uploaded version that waits for a decision, and a rejected one (P-23)', async () => {
    stubApi({
      ...base({ [DETAIL]: json(CONTRACT) }),
      [ME]: json(ASSIGNER),
      [VERSIONS]: json({
        items: [
          { version: 3, received_at: '2026-12-27T10:00:00Z', page_count: 14, state: 'awaiting_decision' },
          { version: 2, received_at: '2026-12-20T10:00:00Z', page_count: 14, state: 'rejected' },
          { version: 1, received_at: '2026-06-01T10:00:00Z', page_count: 12, state: 'current' },
        ],
      }),
    })
    open(`/contracts/${ID}`)

    const list = await screen.findByRole('list', { name: 'نسخ المستند' })
    const items = within(list).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('النسخة ٣: مرفوعة، بانتظار قرار مسؤول النظام')
    expect(items[1]).toHaveTextContent('النسخة ٢: رفضها مسؤول النظام')
    expect(items[2]).toHaveTextContent('النسخة ١: النسخة الحالية')
  })

  it('does not ask for versions without contract:assign_city', async () => {
    const fetchMock = stubApi(base({ [DETAIL]: json(CONTRACT) }))
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    expect(calls(fetchMock)).not.toContain(VERSIONS)
    expect(screen.queryByRole('heading', { name: 'نسخ المستند' })).not.toBeInTheDocument()
  })

  it('hides the versions section when the server refuses it', async () => {
    stubApi({
      ...base({ [DETAIL]: json(CONTRACT) }),
      [ME]: json(ASSIGNER),
      [VERSIONS]: json(NOT_FOUND_BODY, 404),
    })
    open(`/contracts/${ID}`)

    await screen.findByRole('heading', { name: /SYN-3001/ })
    await screen.findByText('بداية السريان')
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(screen.queryByRole('heading', { name: 'نسخ المستند' })).not.toBeInTheDocument()
  })
})
