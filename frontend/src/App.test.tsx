import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from './App'

afterEach(() => {
  cleanup()
})

type Handler = (init: RequestInit | undefined) => Response | Promise<Response>
type Routes = Record<string, Handler>

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

const empty = (status: number) => () => new Response(null, { status })
const json =
  (body: unknown, status = 200) =>
  () =>
    jsonResponse(body, status)

function urlOf(input: RequestInfo | URL): string {
  if (typeof input === 'string') {
    return input
  }
  return input instanceof URL ? input.href : input.url
}

/** Answers by "METHOD path". An unexpected call fails the test instead of passing silently. */
function stubApi(routes: Routes) {
  const fetchMock = vi.fn<typeof fetch>((input, init) => {
    const url = urlOf(input)
    const key = `${init?.method ?? 'GET'} ${url}`
    const handler = routes[key]
    if (handler === undefined) {
      return Promise.reject(new Error(`unexpected request: ${key}`))
    }
    return Promise.resolve(handler(init))
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function calls(fetchMock: ReturnType<typeof stubApi>): string[] {
  return fetchMock.mock.calls.map(([input, init]) => {
    const url = urlOf(input)
    return `${init?.method ?? 'GET'} ${url}`
  })
}

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const DEV_USERS = 'GET /api/auth/dev-users'
const DEV_LOGIN = 'POST /api/auth/dev-login'
const LOGOUT = 'POST /api/auth/logout'
const CONTRACTS = 'GET /api/contracts?limit=20'

const RIYADH = { id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: 'c-2', code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }
const ME_BODY = {
  id: 'u-1',
  display_name: 'City user A (dev)',
  cities: [JEDDAH, RIYADH],
  permissions: ['contract:read'],
}
const DEV_USERS_BODY = {
  users: [
    { username: 'admin', display_name: 'Rent manager (dev)' },
    { username: 'city_a', display_name: 'City user A (dev)' },
  ],
}

function contract(number: string, city = RIYADH, status = 'active') {
  return {
    id: `id-${number}`,
    contract_number: number,
    status,
    effective_from: '2024-01-01',
    effective_to: '2024-12-31',
    city,
  }
}

const SIGNED_IN: Routes = {
  [LIVE]: json({ status: 'ok' }),
  [ME]: json(ME_BODY),
  [CONTRACTS]: json({
    items: [contract('SYN-0001'), contract('SYN-0004', JEDDAH, 'expired')],
    next_cursor: null,
  }),
}
const ANONYMOUS: Routes = {
  [LIVE]: json({ status: 'ok' }),
  [ME]: json({ error: { code: 'unauthorized' } }, 401),
  [DEV_USERS]: json(DEV_USERS_BODY),
}

describe('application shell', () => {
  it('is right-to-left Arabic with the header and the status indicator', async () => {
    stubApi(SIGNED_IN)
    render(<App />)

    expect(screen.getByRole('banner')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('مساعد عقود الإيجار')
    expect(screen.getByRole('main')).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'ok')
    })
    expect(await screen.findByRole('region', { name: 'المحادثة' })).toHaveTextContent(
      'ستظهر المحادثة هنا.',
    )
  })

  it('says so when the server cannot be reached, and shows no data', async () => {
    stubApi({ [LIVE]: empty(500), [ME]: empty(500) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر الاتصال بالخادم.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('treats an unexpected body as an error, not as a signed-in user', async () => {
    stubApi({ [LIVE]: json({ status: 'ok' }), [ME]: json({ status: 'ok' }) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر الاتصال بالخادم.')
  })
})

describe('health indicator', () => {
  it('shows "checking" first, then "ok" when the API is live', async () => {
    const fetchMock = stubApi(ANONYMOUS)
    render(<App />)

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'checking')
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'ok')
    })
    expect(screen.getByRole('status')).toHaveTextContent('الخادم متصل')

    // Same-origin paths only: no host name, same-origin credentials, never cached.
    for (const [url, init] of fetchMock.mock.calls) {
      expect(urlOf(url).startsWith('/api/')).toBe(true)
      expect(init?.cache).toBe('no-store')
      expect(init?.credentials).toBe('same-origin')
    }
    expect(calls(fetchMock)).toContain(LIVE)
  })

  it('shows "down" when the API answers with an error status', async () => {
    stubApi({ ...ANONYMOUS, [LIVE]: json({ error: { code: 'internal_error' } }, 500) })
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
    expect(screen.getByRole('status')).toHaveTextContent('الخادم غير متصل')
  })

  it('shows "down" when the body is not the expected shape', async () => {
    stubApi({ ...ANONYMOUS, [LIVE]: json(['ok']) })
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
  })

  it('shows "down" when the request fails', async () => {
    stubApi({ ...ANONYMOUS, [LIVE]: () => Promise.reject(new TypeError('network error')) })
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
  })
})

describe('development login', () => {
  it('lists the development users when nobody is signed in', async () => {
    stubApi(ANONYMOUS)
    render(<App />)

    const login = await screen.findByRole('region', { name: 'تسجيل الدخول' })
    expect(await within(login).findByRole('button', { name: 'Rent manager (dev)' })).toBeEnabled()
    expect(within(login).getByRole('button', { name: 'City user A (dev)' })).toBeEnabled()
    expect(login).toHaveTextContent('بيئة التطوير فقط')
    // Nothing of a signed-in user is on the page.
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'تسجيل الخروج' })).not.toBeInTheDocument()
  })

  it('sends the user name in the body, never in the address, then shows the user', async () => {
    let signedIn = false
    const fetchMock = stubApi({
      ...SIGNED_IN,
      [ME]: () => (signedIn ? jsonResponse(ME_BODY) : jsonResponse({}, 401)),
      [DEV_USERS]: json(DEV_USERS_BODY),
      [DEV_LOGIN]: () => {
        signedIn = true
        return new Response(null, { status: 204 })
      },
    })
    render(<App />)

    const button = await screen.findByRole('button', { name: 'City user A (dev)' })
    button.click()

    expect(await screen.findByRole('heading', { name: 'City user A (dev)' })).toBeInTheDocument()
    const login = fetchMock.mock.calls.find(([url]) => urlOf(url).endsWith('/auth/dev-login'))
    expect(login?.[0]).toBe('/api/auth/dev-login')
    expect(login?.[1]?.method).toBe('POST')
    expect(login?.[1]?.body).toBe(JSON.stringify({ username: 'city_a' }))
    for (const [url] of fetchMock.mock.calls) {
      expect(urlOf(url)).not.toContain('city_a')
    }
    expect(screen.queryByRole('region', { name: 'تسجيل الدخول' })).not.toBeInTheDocument()
  })

  it('shows one generic message when the login is refused', async () => {
    stubApi({ ...ANONYMOUS, [DEV_LOGIN]: json({ error: { code: 'unauthorized' } }, 401) })
    render(<App />)
    ;(await screen.findByRole('button', { name: 'City user A (dev)' })).click()
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تسجيل الدخول.')
    expect(screen.getByRole('button', { name: 'City user A (dev)' })).toBeEnabled()
  })

  it('says to wait when the login is locked', async () => {
    stubApi({ ...ANONYMOUS, [DEV_LOGIN]: empty(429) })
    render(<App />)
    ;(await screen.findByRole('button', { name: 'City user A (dev)' })).click()
    expect(await screen.findByRole('alert')).toHaveTextContent('محاولات كثيرة')
  })

  it('offers no login where the development login does not exist', async () => {
    stubApi({ ...ANONYMOUS, [DEV_USERS]: json({ error: { code: 'not_found' } }, 404) })
    render(<App />)
    expect(await screen.findByText('تسجيل الدخول غير متاح في هذه البيئة.')).toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })
})

describe('signed-in user', () => {
  it('shows the name, the cities, and exactly the contracts the server returned', async () => {
    const fetchMock = stubApi(SIGNED_IN)
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'City user A (dev)' })).toBeInTheDocument()
    const cities = screen.getByRole('list', { name: 'المدن المسندة إليك' })
    expect(within(cities).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'جدة',
      'الرياض',
    ])

    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent('SYN-0001')
    expect(rows[0]).toHaveTextContent('الرياض')
    expect(rows[0]).toHaveTextContent('ساري')
    expect(rows[0]).toHaveTextContent('2024-01-01 – 2024-12-31')
    expect(rows[1]).toHaveTextContent('SYN-0004')
    expect(rows[1]).toHaveTextContent('جدة')
    expect(rows[1]).toHaveTextContent('منتهٍ')
    expect(within(table).getByText('SYN-0001')).toHaveAttribute('dir', 'ltr')
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    // The client asks for "my contracts" and sends no user, role, or city of its own.
    expect(calls(fetchMock).sort()).toEqual([CONTRACTS, LIVE, ME].sort())
  })

  it('shows the empty state for a user with no contract', async () => {
    stubApi({
      ...SIGNED_IN,
      [ME]: json({ ...ME_BODY, display_name: 'No-city user (dev)', cities: [] }),
      [CONTRACTS]: json({ items: [], next_cursor: null }),
    })
    render(<App />)
    expect(await screen.findByText('لا توجد عقود متاحة لك.')).toBeInTheDocument()
    expect(screen.getByText('لا توجد مدن مسندة إليك.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('loads the next page with the cursor the server gave', async () => {
    const fetchMock = stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({ items: [contract('SYN-0001')], next_cursor: 'U1lOLTAwMDE=' }),
      'GET /api/contracts?limit=20&cursor=U1lOLTAwMDE%3D': json({
        items: [contract('SYN-0002')],
        next_cursor: null,
      }),
    })
    render(<App />)

    ;(await screen.findByRole('button', { name: 'عرض المزيد' })).click()
    expect(await screen.findByText('SYN-0002')).toBeInTheDocument()
    expect(screen.getByText('SYN-0001')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call.includes('/contracts'))).toHaveLength(2)
  })

  it('shows an error, not an empty list, when the contracts cannot be loaded', async () => {
    stubApi({ ...SIGNED_IN, [CONTRACTS]: empty(500) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تحميل العقود.')
    expect(screen.queryByText('لا توجد عقود متاحة لك.')).not.toBeInTheDocument()
  })

  it('rejects a contract list of an unexpected shape', async () => {
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({ items: [{ id: 'x', contract_number: 7 }], next_cursor: null }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تحميل العقود.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('says to wait when the request limit is reached', async () => {
    stubApi({ ...SIGNED_IN, [CONTRACTS]: empty(429) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('طلبات كثيرة')
  })

  it('goes back to the login screen when the session has ended', async () => {
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({ error: { code: 'unauthorized' } }, 401),
      [DEV_USERS]: json(DEV_USERS_BODY),
    })
    render(<App />)
    expect(await screen.findByRole('region', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'City user A (dev)' })).not.toBeInTheDocument()
  })

  it('logs out with a POST and removes the user data from the page', async () => {
    const fetchMock = stubApi({
      ...SIGNED_IN,
      [LOGOUT]: empty(204),
      [DEV_USERS]: json(DEV_USERS_BODY),
    })
    render(<App />)

    ;(await screen.findByRole('button', { name: 'تسجيل الخروج' })).click()

    expect(await screen.findByRole('region', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByText('SYN-0001')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'City user A (dev)' })).not.toBeInTheDocument()
    expect(calls(fetchMock)).toContain(LOGOUT)
  })

  it('leaves the page of a signed-in user even when the logout request fails', async () => {
    stubApi({ ...SIGNED_IN, [LOGOUT]: empty(500), [DEV_USERS]: json(DEV_USERS_BODY) })
    render(<App />)
    ;(await screen.findByRole('button', { name: 'تسجيل الخروج' })).click()
    expect(await screen.findByRole('region', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByText('SYN-0001')).not.toBeInTheDocument()
  })
})
