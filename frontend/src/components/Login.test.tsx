import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { calls, json, jsonResponse, stubApi, urlOf } from '../test/stubApi'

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
      'GET /api/contracts?limit=20': json({ items: [], next_cursor: null }),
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
      'GET /api/contracts?limit=20': json({ items: [], next_cursor: null }),
    })
    render(<App />)
    await fillAndSubmit('m.ahmed', 'secret-pass')
    expect(await screen.findByRole('heading', { name: 'قارئ تجريبي' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('does not continue into the application when the server asks for a new password', async () => {
    const fetchMock = stubApi({
      ...anonymous(),
      [LOGIN]: () => jsonResponse({ must_change_password: true }),
    })
    render(<App />)
    await fillAndSubmit('m.ahmed', 'temporary-pass')

    expect(await screen.findByRole('alert')).toHaveTextContent('يجب تغيير كلمة المرور المؤقتة')
    expect(screen.getByRole('region', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'التنقل الرئيسي' })).not.toBeInTheDocument()
    expect(calls(fetchMock).filter((call) => call === ME)).toHaveLength(1)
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
