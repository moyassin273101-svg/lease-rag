import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { App } from './App'
import { NO_UPCOMING, calls, empty, json, jsonResponse, stubApi, urlOf, type Routes } from './test/stubApi'

beforeEach(() => {
  window.history.replaceState(null, '', '/')
})

afterEach(() => {
  cleanup()
})

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const DEV_USERS = 'GET /api/auth/dev-users'
const DEV_LOGIN = 'POST /api/auth/dev-login'
const LOGOUT = 'POST /api/auth/logout'
const CONTRACTS = 'GET /api/contracts?limit=20&view=current'
const UPCOMING = 'GET /api/contracts?limit=1&view=upcoming'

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
    unconfirmed: [],
    city,
    renewed_by: null,
    renewal_confirmed: false,
  }
}

const SIGNED_IN: Routes = {
  ...NO_UPCOMING,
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
    const nav = await screen.findByRole('navigation', {
      name: 'التنقل الرئيسي',
    })
    expect(within(nav).getByRole('link', { name: 'العقود' })).toHaveAttribute('href', '/contracts')
    expect(within(nav).getByRole('link', { name: 'المحادثة' })).toHaveAttribute('href', '/chat')
    expect(within(nav).queryByRole('link', { name: 'الإدارة' })).not.toBeInTheDocument()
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

    // The indicator appears with the login panel or the top bar, once the session is known.
    expect(await screen.findByRole('status')).toHaveAttribute('data-state', expect.stringMatching(/^(checking|ok)$/))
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
    stubApi({
      ...ANONYMOUS,
      [LIVE]: json({ error: { code: 'internal_error' } }, 500),
    })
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
    stubApi({
      ...ANONYMOUS,
      [LIVE]: () => Promise.reject(new TypeError('network error')),
    })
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

    const button = await screen.findByRole('button', {
      name: 'City user A (dev)',
    })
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
    stubApi({
      ...ANONYMOUS,
      [DEV_LOGIN]: json({ error: { code: 'unauthorized' } }, 401),
    })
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

  it('offers no login when the server cannot say which login it has', async () => {
    stubApi({
      ...ANONYMOUS,
      [DEV_USERS]: json({ error: { code: 'internal_error' } }, 500),
    })
    render(<App />)
    // The password form stays; no development user is offered.
    expect(await screen.findByLabelText('اسم المستخدم')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'دخول' })).toBeInTheDocument()
    await waitFor(() => {
      expect(screen.queryByText(/بيئة التطوير فقط/)).not.toBeInTheDocument()
    })
    expect(screen.queryByRole('button', { name: /\(dev\)/ })).not.toBeInTheDocument()
  })
})

// P-18: where the development login does not exist (404), the username and password form.
const PASSWORD_LOGIN = 'POST /api/auth/login'
const PASSWORD_CHANGE = 'POST /api/auth/password'
const NO_DEV_LOGIN = {
  [DEV_USERS]: json({ error: { code: 'not_found' } }, 404),
}

/** /me answers 401 until a login succeeded, then the user (with the given must-change flag). */
function meAfterLogin(state: { signedIn: boolean; mustChange: boolean }) {
  return () =>
    state.signedIn
      ? jsonResponse({ ...ME_BODY, must_change_password: state.mustChange })
      : jsonResponse({ error: { code: 'unauthorized' } }, 401)
}

function fillLogin(username: string, password: string) {
  fireEvent.change(screen.getByLabelText('اسم المستخدم'), {
    target: { value: username },
  })
  fireEvent.change(screen.getByLabelText('كلمة المرور'), {
    target: { value: password },
  })
  fireEvent.click(screen.getByRole('button', { name: 'دخول' }))
}

describe('password login (P-18)', () => {
  it('sends the name and password in the body only, then shows the contracts', async () => {
    const state = { signedIn: false, mustChange: false }
    const fetchMock = stubApi({
      ...SIGNED_IN,
      ...NO_DEV_LOGIN,
      [ME]: meAfterLogin(state),
      [PASSWORD_LOGIN]: () => {
        state.signedIn = true
        return jsonResponse({ must_change_password: false })
      },
    })
    render(<App />)
    await screen.findByLabelText('اسم المستخدم')
    fillLogin(' user.a ', 'synthetic-secret-value')
    expect(await screen.findByRole('link', { name: 'SYN-0001' })).toBeInTheDocument()
    const login = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')
    expect(login?.[0]).toBe('/api/auth/login')
    expect(login?.[1]?.body).toBe(
      JSON.stringify({
        username: 'user.a',
        password: 'synthetic-secret-value',
      }),
    )
    for (const [url] of fetchMock.mock.calls) {
      expect(urlOf(url)).not.toContain('synthetic-secret-value')
      expect(urlOf(url)).not.toContain('user.a')
    }
  })

  it('shows one generic message for every refusal and clears the password', async () => {
    stubApi({
      ...ANONYMOUS,
      ...NO_DEV_LOGIN,
      [PASSWORD_LOGIN]: json({ error: { code: 'unauthorized' } }, 401),
    })
    render(<App />)
    await screen.findByLabelText('اسم المستخدم')
    fillLogin('user.a', 'wrong-password-value')
    // The branded form (P-22F): one sentence that never says whether the name exists.
    expect(await screen.findByRole('alert')).toHaveTextContent('اسم المستخدم أو كلمة المرور غير صحيحة.')
    expect(screen.getByLabelText('كلمة المرور')).toHaveValue('')
  })

  it('with a temporary password shows only the change screen until it is replaced', async () => {
    const state = { signedIn: false, mustChange: true }
    const fetchMock = stubApi({
      ...SIGNED_IN,
      ...NO_DEV_LOGIN,
      [ME]: meAfterLogin(state),
      [PASSWORD_LOGIN]: () => {
        state.signedIn = true
        return jsonResponse({ must_change_password: true })
      },
      [PASSWORD_CHANGE]: () => {
        state.mustChange = false
        return new Response(null, { status: 204 })
      },
    })
    render(<App />)
    await screen.findByLabelText('اسم المستخدم')
    fillLogin('user.a', 'temporary-value-1')
    expect(
      await screen.findByText('كلمة المرور الحالية مؤقتة: غيّرها للمتابعة.'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(CONTRACTS)

    fireEvent.change(screen.getByLabelText('كلمة المرور الحالية'), {
      target: { value: 'temporary-value-1' },
    })
    fireEvent.change(screen.getByLabelText('كلمة المرور الجديدة'), {
      target: { value: 'a-new-long-password' },
    })
    fireEvent.change(screen.getByLabelText('تأكيد كلمة المرور الجديدة'), {
      target: { value: 'a-new-long-password' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByRole('link', { name: 'SYN-0001' })).toBeInTheDocument()
    const change = fetchMock.mock.calls.find(([url]) => urlOf(url) === '/api/auth/password')
    expect(change?.[1]?.body).toBe(
      JSON.stringify({
        current_password: 'temporary-value-1',
        new_password: 'a-new-long-password',
      }),
    )
  })

  it('checks the new password locally before sending it', async () => {
    const state = { signedIn: true, mustChange: true }
    const fetchMock = stubApi({
      ...SIGNED_IN,
      ...NO_DEV_LOGIN,
      [ME]: meAfterLogin(state),
    })
    render(<App />)
    await screen.findByLabelText('كلمة المرور الحالية')
    fireEvent.change(screen.getByLabelText('كلمة المرور الحالية'), {
      target: { value: 'x' },
    })
    fireEvent.change(screen.getByLabelText('كلمة المرور الجديدة'), {
      target: { value: 'a-new-long-password' },
    })
    fireEvent.change(screen.getByLabelText('تأكيد كلمة المرور الجديدة'), {
      target: { value: 'a-different-password' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('غير متطابقتين')
    expect(calls(fetchMock)).not.toContain(PASSWORD_CHANGE)
  })
})

describe('signed-in user', () => {
  it('shows the name, the cities, and exactly the contracts the server returned', async () => {
    const fetchMock = stubApi(SIGNED_IN)
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'City user A (dev)' })).toBeInTheDocument()
    const cities = screen.getByRole('list', { name: 'المدن المسندة إليك' })
    expect(
      within(cities)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['جدة', 'الرياض'])

    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(rows[0]).toHaveTextContent('SYN-0001')
    expect(rows[0]).toHaveTextContent('الرياض')
    expect(rows[0]).toHaveTextContent('ساري')
    expect(rows[0]).toHaveTextContent('١ يناير ٢٠٢٤ – ٣١ ديسمبر ٢٠٢٤')
    expect(rows[1]).toHaveTextContent('SYN-0004')
    expect(rows[1]).toHaveTextContent('جدة')
    expect(rows[1]).toHaveTextContent('منتهي')
    expect(within(table).getByText('SYN-0001')).toHaveAttribute('dir', 'ltr')
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    // The client asks for "my contracts" and sends no user, role, or city of its own.
    expect(calls(fetchMock).sort()).toEqual([CONTRACTS, UPCOMING, LIVE, ME].sort())
  })

  it('shows the empty state for a user with no contract', async () => {
    stubApi({
      ...SIGNED_IN,
      [ME]: json({
        ...ME_BODY,
        display_name: 'No-city user (dev)',
        cities: [],
      }),
      [CONTRACTS]: json({ items: [], next_cursor: null }),
    })
    render(<App />)
    expect(await screen.findByText('لا توجد عقود سارية متاحة لك.')).toBeInTheDocument()
    expect(screen.getByText('لا توجد مدن مسندة إليك.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('marks an unconfirmed date in the contracts list, and only that one', async () => {
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({
        items: [{ ...contract('SYN-0001'), unconfirmed: ['effective_from', 'effective_to'] }, contract('SYN-0004')],
        next_cursor: null,
      }),
    })
    render(<App />)
    const rows = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent(
      '١ يناير ٢٠٢٤ (مستخرج آليًا — غير مؤكد) – ٣١ ديسمبر ٢٠٢٤ (مستخرج آليًا — غير مؤكد)',
    )
    expect(rows[1]).not.toHaveTextContent('غير مؤكد')
  })

  it('shows the showroom name in the contracts list, marked while it is unconfirmed', async () => {
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({
        items: [
          { ...contract('SYN-0001'), showroom_name: 'معرض العليا', unconfirmed: ['showroom_name'] },
          { ...contract('SYN-0004'), showroom_name: 'معرض النخيل' },
          contract('SYN-0005'),
        ],
        next_cursor: null,
      }),
    })
    render(<App />)
    const table = await screen.findByRole('table')
    expect(within(table).getByRole('columnheader', { name: 'المعرض' })).toBeInTheDocument()
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows[0]).toHaveTextContent('معرض العليا (مستخرج آليًا — غير مؤكد)')
    expect(rows[1]).toHaveTextContent('معرض النخيل')
    expect(rows[1]).not.toHaveTextContent('غير مؤكد')
    expect(rows[2]).toHaveTextContent('—')
  })

  it('shows «كل المدن» in the header for a user with contract:read_all', async () => {
    stubApi({
      ...SIGNED_IN,
      [ME]: json({ ...ME_BODY, cities: [], permissions: ['contract:read', 'contract:read_all'] }),
      [CONTRACTS]: json({ items: [], next_cursor: null }),
    })
    render(<App />)
    expect(await screen.findByText('كل المدن')).toBeInTheDocument()
    expect(screen.queryByText('لا توجد مدن مسندة إليك.')).not.toBeInTheDocument()
  })

  it('loads the next page with the cursor the server gave', async () => {
    const fetchMock = stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({
        items: [contract('SYN-0001')],
        next_cursor: 'U1lOLTAwMDE=',
      }),
      'GET /api/contracts?limit=20&cursor=U1lOLTAwMDE%3D&view=current': json({
        items: [contract('SYN-0002')],
        next_cursor: null,
      }),
    })
    render(<App />)

    ;(await screen.findByRole('button', { name: 'عرض المزيد' })).click()
    expect(await screen.findByText('SYN-0002')).toBeInTheDocument()
    expect(screen.getByText('SYN-0001')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call.includes('/contracts?limit=20'))).toHaveLength(2)
  })

  it('shows an error, not an empty list, when the contracts cannot be loaded', async () => {
    stubApi({ ...SIGNED_IN, [CONTRACTS]: empty(500) })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تحميل العقود.')
    expect(screen.queryByText('لا توجد عقود سارية متاحة لك.')).not.toBeInTheDocument()
  })

  it('rejects a contract list of an unexpected shape', async () => {
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: json({
        items: [{ id: 'x', contract_number: 7 }],
        next_cursor: null,
      }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر تحميل العقود.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('says to wait when the request limit is reached, and recovers on the next search', async () => {
    let limited = true
    stubApi({
      ...SIGNED_IN,
      [CONTRACTS]: () =>
        limited
          ? new Response(null, { status: 429 })
          : jsonResponse({ items: [contract('SYN-0001')], next_cursor: null }),
    })
    render(<App />)
    expect(await screen.findByRole('alert')).toHaveTextContent('طلبات كثيرة. حاول مرة أخرى بعد قليل.')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()

    limited = false
    fireEvent.click(screen.getByRole('button', { name: 'بحث في القائمة' }))
    expect(await screen.findByRole('link', { name: 'SYN-0001' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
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
    stubApi({
      ...SIGNED_IN,
      [LOGOUT]: empty(500),
      [DEV_USERS]: json(DEV_USERS_BODY),
    })
    render(<App />)
    ;(await screen.findByRole('button', { name: 'تسجيل الخروج' })).click()
    expect(await screen.findByRole('region', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByText('SYN-0001')).not.toBeInTheDocument()
  })
})
