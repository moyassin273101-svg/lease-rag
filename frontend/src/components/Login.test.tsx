import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { NO_UPCOMING, calls, json, jsonResponse, stubApi, urlOf } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const DEV_USERS = 'GET /api/auth/dev-users'
const LOGIN = 'POST /api/auth/login'

const ME_BODY = {
  id: 'user-login-test',
  display_name: 'قارئ تجريبي',
  cities: [{ id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }],
  permissions: ['contract:read'],
}

const DEV_USERS_BODY = {
  users: [
    { username: 'city_a', display_name: 'City user A (dev)' },
    { username: 'nocity', display_name: 'No-city user (dev)' },
  ],
}

function anonymous(extra: Record<string, () => Response> = {}) {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json({}, 401),
    [DEV_USERS]: json(DEV_USERS_BODY),
    ...extra,
  }
}

async function fillAndSubmit(username: string, password: string) {
  fireEvent.change(await screen.findByLabelText('اسم المستخدم'), { target: { value: username } })
  fireEvent.change(screen.getByLabelText('كلمة المرور'), { target: { value: password } })
  fireEvent.click(screen.getByRole('button', { name: 'دخول' }))
}

beforeEach(() => {
  window.history.replaceState(null, '', '/login')
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
})

describe('login form', () => {
  it('has labelled fields, a password input and the dev picker without the no-city user', async () => {
    stubApi(anonymous())
    render(<App />)

    const card = await screen.findByRole('region', { name: 'تسجيل الدخول' })
    expect(within(card).getByLabelText('اسم المستخدم')).toHaveAttribute('autocomplete', 'username')
    expect(within(card).getByLabelText('كلمة المرور')).toHaveAttribute('type', 'password')
    expect(await within(card).findByRole('button', { name: 'City user A (dev)' })).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'No-city user (dev)' })).not.toBeInTheDocument()
  })

  it('posts the name and password in the body only, then signs in', async () => {
    let signedIn = false
    const fetchMock = stubApi({
      ...anonymous(),
      [ME]: () => (signedIn ? jsonResponse(ME_BODY) : jsonResponse({}, 401)),
      [LOGIN]: () => {
        signedIn = true
        return new Response(null, { status: 204 })
      },
      ...NO_UPCOMING,
      'GET /api/contracts?limit=20&view=current': json({ items: [], next_cursor: null }),
    })
    render(<App />)
    await fillAndSubmit('m.ahmed', 'secret-pass')

    expect(await screen.findByRole('heading', { name: 'قارئ تجريبي' })).toBeInTheDocument()
    const call = fetchMock.mock.calls.find(([input]) => urlOf(input) === '/api/auth/login')
    expect(call?.[1]?.body).toBe(JSON.stringify({ username: 'm.ahmed', password: 'secret-pass' }))
    for (const [input] of fetchMock.mock.calls) {
      expect(urlOf(input)).not.toContain('secret-pass')
      expect(urlOf(input)).not.toContain('m.ahmed')
    }
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0)
  })

  it.each([
    ['an empty 200', () => new Response('', { status: 200 })],
    ['a 200 with {must_change_password: false}', () => jsonResponse({ must_change_password: false })],
  ])('accepts %s as a successful login', async (_name, answer) => {
    let signedIn = false
    stubApi({
      ...anonymous(),
      [ME]: () => (signedIn ? jsonResponse(ME_BODY) : jsonResponse({}, 401)),
      [LOGIN]: () => {
        signedIn = true
        return answer()
      },
      ...NO_UPCOMING,
      'GET /api/contracts?limit=20&view=current': json({ items: [], next_cursor: null }),
    })
    render(<App />)
    await fillAndSubmit('m.ahmed', 'secret-pass')
    expect(await screen.findByRole('heading', { name: 'قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each([401, 422])(
    'a %i says the same thing for an unknown user and a wrong password, and clears the password',
    async (status) => {
      stubApi(anonymous({ [LOGIN]: json({ error: { code: 'unauthorized', message: 'no such user' } }, status) }))
      render(<App />)
      await fillAndSubmit('nobody', 'wrong')

      const alert = await screen.findByRole('alert')
      expect(alert).toHaveTextContent('اسم المستخدم أو كلمة المرور غير صحيحة.')
      expect(alert).not.toHaveTextContent(/nobody|no such user|غير موجود/)
      expect(screen.getByLabelText('كلمة المرور')).toHaveValue('')
    },
  )

  it.each([
    [429, 'محاولات كثيرة'],
    [404, 'غير متاح بعد'],
    [500, 'تعذّر تسجيل الدخول.'],
  ])('a %i shows a neutral message', async (status, text) => {
    stubApi(anonymous({ [LOGIN]: json({}, status) }))
    render(<App />)
    await fillAndSubmit('m.ahmed', 'x')
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })

  it('asks for both fields without sending a request', async () => {
    const fetchMock = stubApi(anonymous())
    render(<App />)
    await fillAndSubmit('m.ahmed', '')
    expect(await screen.findByRole('alert')).toHaveTextContent('أدخل اسم المستخدم وكلمة المرور.')
    expect(calls(fetchMock)).not.toContain(LOGIN)
  })

  it('outside development offers no picker and does not ask for the dev users', async () => {
    vi.stubEnv('DEV', false)
    const fetchMock = stubApi(anonymous())
    render(<App />)
    expect(await screen.findByLabelText('اسم المستخدم')).toBeInTheDocument()
    await waitFor(() => {
      expect(calls(fetchMock)).toContain(LIVE)
    })
    expect(calls(fetchMock)).not.toContain(DEV_USERS)
    expect(screen.queryByText(/بيئة التطوير فقط/)).not.toBeInTheDocument()
  })
})

describe('logo', () => {
  it('loads /branding/logo.svg and falls back to the text block when it is missing', async () => {
    stubApi(anonymous())
    render(<App />)

    const images = await screen.findAllByRole('img', { name: 'درعة · DERAAH' })
    expect(images[0]).toHaveAttribute('src', '/branding/logo.svg')
    for (const image of images) {
      fireEvent.error(image)
    }
    const fallbacks = await screen.findAllByRole('img', { name: 'درعة · DERAAH' })
    for (const fallback of fallbacks) {
      expect(fallback.tagName).toBe('SPAN')
      expect(fallback).toHaveTextContent('درعة')
      expect(fallback).toHaveTextContent('DERAAH')
    }
  })
})

describe('change-password step (P-18) in the branded shell', () => {
  const PASSWORD_CHANGE = 'POST /api/auth/password'
  const PENDING = { ...ME_BODY, must_change_password: true }

  function pending(answer: () => Response) {
    window.history.replaceState(null, '', '/contracts')
    return stubApi({
      [LIVE]: json({ status: 'ok' }),
      [ME]: json(PENDING),
      [PASSWORD_CHANGE]: answer,
    })
  }

  async function change(current: string, next: string) {
    fireEvent.change(await screen.findByLabelText('كلمة المرور الحالية'), {
      target: { value: current },
    })
    fireEvent.change(screen.getByLabelText('كلمة المرور الجديدة'), { target: { value: next } })
    fireEvent.change(screen.getByLabelText('تأكيد كلمة المرور الجديدة'), {
      target: { value: next },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
  }

  it('blocks every other screen: no menu, no contracts request, no change link', async () => {
    const fetchMock = pending(() => new Response(null, { status: 204 }))
    render(<App />)

    expect(await screen.findByRole('region', { name: 'تغيير كلمة المرور' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'التنقل الرئيسي' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'تغيير كلمة المرور' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'تسجيل الخروج' })).toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call.includes('/contracts'))).toEqual([])
  })

  it('a wrong current password keeps the session and says so; the fields are cleared', async () => {
    pending(() => json({ error: { code: 'unauthorized' } }, 401)())
    render(<App />)
    await change('not-the-current', 'a-new-long-password')

    expect(await screen.findByRole('alert')).toHaveTextContent('كلمة المرور الحالية غير صحيحة.')
    expect(screen.getByRole('region', { name: 'تغيير كلمة المرور' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'تسجيل الدخول' })).not.toBeInTheDocument()
    expect(screen.getByLabelText('كلمة المرور الحالية')).toHaveValue('')
  })

  it.each([
    [429, 'محاولات كثيرة'],
    [422, 'من 12 إلى 128 حرفًا'],
  ])('a %i shows the lockout or policy message', async (status, text) => {
    pending(() => json({ error: { code: 'x' } }, status)())
    render(<App />)
    await change('temporary-value-1', 'a-new-long-password')
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
  })
})

describe('session checks', () => {
  it('ignores a /me answer that arrives after logout', async () => {
    window.history.replaceState(null, '', '/contracts')
    let release: (response: Response) => void = () => undefined
    let meCalls = 0
    stubApi({
      [LIVE]: json({ status: 'ok' }),
      [ME]: () => {
        meCalls += 1
        if (meCalls === 1) {
          return jsonResponse({ ...ME_BODY, must_change_password: true })
        }
        // The check after the password change: held until after the logout.
        return new Promise<Response>((resolve) => {
          release = resolve
        })
      },
      'POST /api/auth/password': () => new Response(null, { status: 204 }),
      'POST /api/auth/logout': () => new Response(null, { status: 204 }),
      [DEV_USERS]: json(DEV_USERS_BODY),
    })
    render(<App />)

    fireEvent.change(await screen.findByLabelText('كلمة المرور الحالية'), {
      target: { value: 'temporary-value-1' },
    })
    fireEvent.change(screen.getByLabelText('كلمة المرور الجديدة'), {
      target: { value: 'a-new-long-password' },
    })
    fireEvent.change(screen.getByLabelText('تأكيد كلمة المرور الجديدة'), {
      target: { value: 'a-new-long-password' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'حفظ' }))
    await waitFor(() => {
      expect(meCalls).toBe(2)
    })
    fireEvent.click(screen.getByRole('button', { name: 'تسجيل الخروج' }))
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()

    release(jsonResponse(ME_BODY))
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(screen.getByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'قارئ تجريبي' })).not.toBeInTheDocument()
  })
})
