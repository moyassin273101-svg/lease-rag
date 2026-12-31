// P-23, the smaller parts: the search on the reader list and the upload grant on the users
// screen. Every value is synthetic (CLAUDE.md rule 15).
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { App } from '../App'
import { parseAdminUser, userChangeBody } from '../api/admin'
import { NO_UPCOMING, calls, json, stubApi, urlOf, type Routes } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const CONTRACTS = 'GET /api/contracts?limit=20&view=current'
const USERS = 'GET /api/admin/users'

const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const USER_ID = '33333333-3333-4333-8333-333333333333'
const ADMIN_ID = '44444444-4444-4444-8444-444444444444'
const BOTH_ID = '55555555-5555-4555-8555-555555555555'
const PATCH_USER = `PATCH /api/admin/users/${USER_ID}`

const contract = (id: string, number: string, showroom: string | null = null) => ({
  id,
  contract_number: number,
  showroom_name: showroom,
  city: RIYADH,
  status: 'active',
  renewed_by: null,
  renewal_confirmed: false,
  effective_from: '2025-01-01',
  effective_to: '2025-12-31',
  unconfirmed: [],
  archived: false,
})

const FIRST = contract('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1', 'SYN-9001', 'معرض النخيل التجريبي')
const SECOND = contract('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2', 'SYN-9002')

function routes(me: unknown, extra: Routes = {}): Routes {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(me), ...NO_UPCOMING, ...extra }
}

function open(path: string) {
  window.history.replaceState(null, '', path)
  render(<App />)
}

afterEach(() => {
  cleanup()
})

describe('reader contracts list: search (P-23)', () => {
  const READER = { display_name: 'قارئ تجريبي', cities: [RIYADH], permissions: ['contract:read'] }
  const query = (q: string, cursor?: string) =>
    `GET /api/contracts?${new URLSearchParams({ limit: '20', ...(cursor === undefined ? {} : { cursor }), view: 'current', q }).toString()}`

  it('sends the trimmed text as q, shows what the server returns, and pages with the same q', async () => {
    const fetchMock = stubApi(
      routes(READER, {
        [CONTRACTS]: json({ items: [FIRST, SECOND], next_cursor: null }),
        [query('النخيل')]: json({ items: [FIRST], next_cursor: 'c2' }),
        [query('النخيل', 'c2')]: json({ items: [SECOND], next_cursor: null }),
      }),
    )
    open('/contracts')
    await screen.findByText('SYN-9002')
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: '  النخيل ' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    await screen.findByRole('button', { name: 'عرض المزيد' })
    expect(screen.getByText('SYN-9001')).toBeInTheDocument()
    expect(screen.queryByText('SYN-9002')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'عرض المزيد' }))
    expect(await screen.findByText('SYN-9002')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain(query('النخيل', 'c2'))
    // The page's own address never carries the typed text.
    expect(window.location.search).toBe('')
  })

  it('a further page that arrives after a new search began is dropped', async () => {
    let late: (response: Response) => void = () => undefined
    stubApi(
      routes(READER, {
        [CONTRACTS]: json({ items: [FIRST], next_cursor: 'c2' }),
        'GET /api/contracts?limit=20&cursor=c2&view=current': () => new Promise<Response>((resolve) => { late = resolve }),
        [query('النخيل')]: json({ items: [SECOND], next_cursor: null }),
      }),
    )
    open('/contracts')
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'النخيل' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    await screen.findByText('SYN-9002')
    // The page of the older listing arrives now, with a cursor of its own.
    late(new Response(JSON.stringify({ items: [FIRST], next_cursor: 'c3' }), { status: 200 }))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByText('SYN-9001')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
  })

  it('an empty search goes back to the whole list, and no match says so', async () => {
    const fetchMock = stubApi(
      routes(READER, {
        [CONTRACTS]: json({ items: [FIRST], next_cursor: null }),
        [query('zzz')]: json({ items: [], next_cursor: null }),
        'GET /api/contracts?limit=1&view=upcoming&q=zzz': json({ items: [], next_cursor: null }),
        'GET /api/contracts?limit=1&view=archive&q=zzz': json({ items: [], next_cursor: null }),
      }),
    )
    open('/contracts')
    await screen.findByText('SYN-9001')
    const input = screen.getByLabelText('رقم العقد أو اسم المعرض')
    fireEvent.change(input, { target: { value: 'zzz' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    expect(await screen.findByText('لا توجد عقود مطابقة.')).toBeInTheDocument()
    fireEvent.change(input, { target: { value: '   ' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    expect(await screen.findByText('SYN-9001')).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === CONTRACTS)).toHaveLength(2)
  })

  it('a 422 says the text is not valid and does not repeat it', async () => {
    stubApi(
      routes(READER, {
        [CONTRACTS]: json({ items: [FIRST], next_cursor: null }),
        [query('نص مرفوض')]: json({ error: { code: 'validation_error' } }, 422),
      }),
    )
    open('/contracts')
    await screen.findByText('SYN-9001')
    fireEvent.change(screen.getByLabelText('رقم العقد أو اسم المعرض'), { target: { value: 'نص مرفوض' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('عبارة البحث غير صالحة.')
    expect(alert).not.toHaveTextContent('نص مرفوض')
  })
})

describe('users screen: the upload grant (P-23)', () => {
  const MANAGER = { display_name: 'مسؤول تجريبي', cities: [], permissions: ['user:manage', 'contract:upload'] }
  const user = (change: Record<string, unknown> = {}) => ({
    id: USER_ID,
    display_name: 'قارئ تجريبي',
    is_active: true,
    cities: [RIYADH],
    roles: ['city_reader'],
    can_upload: false,
    ...change,
  })

  function bodyOf(fetchMock: ReturnType<typeof stubApi>): unknown {
    const call = fetchMock.mock.calls.find(([input, init]) => `${init?.method ?? 'GET'} ${urlOf(input)}` === PATCH_USER)
    return JSON.parse(call?.[1]?.body as string) as unknown
  }

  function rowOf(): HTMLElement {
    const row = screen.getByText('قارئ تجريبي').closest('tr')
    if (row === null) {
      throw new Error('no row')
    }
    return row
  }

  it('grants with exactly {can_upload: true}', async () => {
    const fetchMock = stubApi(
      routes(MANAGER, { [USERS]: json({ items: [user()] }), [PATCH_USER]: json(user({ can_upload: true })) }),
    )
    open('/admin/users')
    fireEvent.click(await screen.findByRole('button', { name: 'منح صلاحية الرفع للمستخدم قارئ تجريبي' }))
    expect(await screen.findByText('مُنح قارئ تجريبي صلاحية رفع العقود.')).toBeInTheDocument()
    expect(bodyOf(fetchMock)).toEqual({ can_upload: true })
  })

  it('takes the grant away only after a confirmation step, with exactly {can_upload: false}', async () => {
    const fetchMock = stubApi(
      routes(MANAGER, {
        [USERS]: json({ items: [user({ can_upload: true, roles: ['city_reader', 'contract_uploader'] })] }),
        [PATCH_USER]: json(user()),
      }),
    )
    open('/admin/users')
    await screen.findByText('قارئ تجريبي')
    expect(within(rowOf()).getByText('يرفع العقود')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'سحب صلاحية الرفع من قارئ تجريبي' }))
    expect(calls(fetchMock)).not.toContain(PATCH_USER)
    fireEvent.click(screen.getByRole('button', { name: 'تأكيد السحب' }))
    expect(await screen.findByText('سُحبت صلاحية رفع العقود من قارئ تجريبي.')).toBeInTheDocument()
    expect(bodyOf(fetchMock)).toEqual({ can_upload: false })
  })

  it('a 403 says the actor may not hold the grant', async () => {
    stubApi(routes(MANAGER, { [USERS]: json({ items: [user()] }), [PATCH_USER]: json({ error: {} }, 403) }))
    open('/admin/users')
    fireEvent.click(await screen.findByRole('button', { name: 'منح صلاحية الرفع للمستخدم قارئ تجريبي' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('لا تملك أنت صلاحية رفع العقود')
  })

  it('offers no switch when the server does not report can_upload, or without user:manage', async () => {
    const withoutField = { ...user() } as Record<string, unknown>
    delete withoutField['can_upload']
    stubApi(routes(MANAGER, { [USERS]: json({ items: [withoutField] }) }))
    open('/admin/users')
    await screen.findByText('قارئ تجريبي')
    expect(screen.queryByRole('button', { name: /صلاحية الرفع/ })).not.toBeInTheDocument()
    cleanup()

    stubApi(
      routes(
        { ...MANAGER, permissions: ['user:manage_cities'] },
        { [USERS]: json({ items: [user()] }), 'GET /api/cities': json({ items: [RIYADH] }) },
      ),
    )
    open('/admin/users')
    await screen.findByText('قارئ تجريبي')
    expect(screen.queryByRole('button', { name: /صلاحية الرفع/ })).not.toBeInTheDocument()
  })

  it('an administrator without the uploader role is not shown as «لا»: a neutral text, and no grant', async () => {
    stubApi(
      routes(MANAGER, {
        [USERS]: json({
          items: [
            user(),
            user({ id: ADMIN_ID, display_name: 'مسؤول آخر تجريبي', roles: ['administrator', 'reader_all'] }),
            user({
              id: BOTH_ID,
              display_name: 'مسؤول يرفع تجريبي',
              roles: ['administrator', 'contract_uploader'],
              can_upload: true,
            }),
          ],
        }),
      }),
    )
    open('/admin/users')
    const cell = (name: string) => {
      const row = screen.getByText(name).closest('tr')
      if (row === null) {
        throw new Error('no row')
      }
      return within(row)
    }
    await screen.findByText('مسؤول آخر تجريبي')
    const admin = cell('مسؤول آخر تجريبي')
    expect(admin.getByText('الرفع ضمن دور مسؤول النظام')).toBeInTheDocument()
    expect(admin.queryByText('لا')).not.toBeInTheDocument()
    expect(admin.queryByRole('button', { name: /صلاحية الرفع/ })).not.toBeInTheDocument()
    // The uploader role itself is shown and taken away as for anyone.
    const both = cell('مسؤول يرفع تجريبي')
    expect(both.getByText('يرفع العقود')).toBeInTheDocument()
    expect(both.getByRole('button', { name: 'سحب صلاحية الرفع من مسؤول يرفع تجريبي' })).toBeInTheDocument()
    // Taking it away says what stays: the administrator role still uploads.
    fireEvent.click(both.getByRole('button', { name: 'سحب صلاحية الرفع من مسؤول يرفع تجريبي' }))
    expect(both.getByText(/سحب منحة الرفع الإضافية من مسؤول يرفع تجريبي؟ يبقى قادرًا على رفع العقود ضمن دور مسؤول النظام\./)).toBeInTheDocument()
    expect(both.queryByText(/لن يتمكن من الرفع/)).not.toBeInTheDocument()
    fireEvent.click(both.getByRole('button', { name: 'إلغاء' }))
    // A user without the administrator role keeps «لا» and the grant.
    const reader = cell('قارئ تجريبي')
    expect(reader.getByText('لا')).toBeInTheDocument()
    expect(reader.getByRole('button', { name: 'منح صلاحية الرفع للمستخدم قارئ تجريبي' })).toBeInTheDocument()
  })

  it('parser and body', () => {
    expect(parseAdminUser(user({ can_upload: true }))?.canUpload).toBe(true)
    expect(parseAdminUser(user({ can_upload: 'yes' }))).toBeNull()
    expect(userChangeBody({ canUpload: false })).toEqual({ can_upload: false })
    expect(userChangeBody({ isActive: true })).toEqual({ is_active: true })
  })
})
