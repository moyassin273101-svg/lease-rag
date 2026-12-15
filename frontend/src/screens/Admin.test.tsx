import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { json, stubApi } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'

function meWith(permissions: string[]) {
  return {
    id: 'user-admin-test',
    display_name: 'مستخدم إداري (تجريبي)',
    cities: [],
    permissions,
  }
}

const ADMIN = meWith([
  'contract:read',
  'contract:assign_city',
  'city:manage',
  'user:manage',
  'user:manage_cities',
])

function routesFor(me: unknown) {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json(me),
  }
}

function rowOf(target: string | HTMLElement): HTMLElement {
  const element = typeof target === 'string' ? screen.getByText(target) : target
  const row = element.closest('tr')
  if (row === null) {
    throw new Error('no table row for the given element')
  }
  return row
}

beforeEach(() => {
  window.history.replaceState(null, '', '/admin')
})

afterEach(() => {
  cleanup()
})

describe('admin screens', () => {
  it('shows the admin menu and tabs only to users with admin permissions', async () => {
    stubApi(routesFor(ADMIN))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).getByRole('link', { name: 'الإدارة' })).toHaveAttribute('href', '/admin')

    // /admin has no screen of its own: it opens the first allowed tab.
    expect(
      await screen.findByRole('heading', { name: 'العقود بانتظار تأكيد المدينة' }),
    ).toBeInTheDocument()
    const tabs = screen.getByRole('navigation', { name: 'أقسام الإدارة' })
    expect(within(tabs).getByRole('link', { name: 'العقود بانتظار المدينة' })).toBeInTheDocument()
    expect(within(tabs).getByRole('link', { name: 'المدن' })).toBeInTheDocument()
    expect(within(tabs).getByRole('link', { name: 'المستخدمون' })).toBeInTheDocument()
  })

  it('shows no admin menu or admin screen to a user without an admin permission', async () => {
    stubApi(routesFor(meWith(['contract:read'])))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).queryByRole('link', { name: 'الإدارة' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
  })

  it('shows only the admin tabs the permissions cover', async () => {
    window.history.replaceState(null, '', '/admin/users')
    stubApi(routesFor(meWith(['contract:read', 'city:manage'])))
    render(<App />)

    const tabs = await screen.findByRole('navigation', { name: 'أقسام الإدارة' })
    expect(within(tabs).getByRole('link', { name: 'المدن' })).toBeInTheDocument()
    expect(within(tabs).queryByRole('link', { name: 'المستخدمون' })).not.toBeInTheDocument()
    expect(within(tabs).queryByRole('link', { name: 'العقود بانتظار المدينة' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
  })

  it('lists the pending queue with the suggestion, an Arabic date, and a mock badge', async () => {
    window.history.replaceState(null, '', '/admin/pending')
    stubApi(routesFor(ADMIN))
    render(<App />)

    expect(
      await screen.findByRole('heading', { name: 'العقود بانتظار تأكيد المدينة' }),
    ).toBeInTheDocument()
    expect(screen.getAllByRole('note').length).toBeGreaterThan(0)
    expect(screen.getAllByRole('note')[0]).toHaveTextContent('mock')

    const table = await screen.findByRole('table', { name: 'عقود بانتظار تأكيد المدينة' })
    expect(within(table).getAllByRole('row')).toHaveLength(4)

    const first = rowOf('SYN-1001')
    expect(first).toHaveTextContent('الرياض')
    expect(within(first).getByText('٨٢٪')).toBeInTheDocument()
    expect(within(first).getByText('١٢')).toBeInTheDocument()
    expect(within(first).getByText('١٠ ديسمبر ٢٠٢٦')).toBeInTheDocument()

    const noSuggestion = rowOf('SYN-1003')
    expect(within(noSuggestion).getByText('لا يوجد اقتراح')).toBeInTheDocument()
    expect(within(noSuggestion).getByRole('button', { name: 'تأكيد المدينة' })).toBeDisabled()
  })

  it('confirms a city in the mock and removes the contract from the queue', async () => {
    window.history.replaceState(null, '', '/admin/pending')
    stubApi(routesFor(ADMIN))
    render(<App />)

    const row = rowOf(await screen.findByText('SYN-1003'))
    const select = within(row).getByLabelText('اختيار مدينة للعقد SYN-1003')
    fireEvent.change(select, { target: { value: 'city-dammam' } })
    fireEvent.click(within(row).getByRole('button', { name: 'تأكيد المدينة' }))

    expect(await screen.findByText(/تم تأكيد مدينة العقد SYN-1003: الدمام/)).toBeInTheDocument()
    expect(screen.queryByText('SYN-1003')).not.toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'عقود بانتظار تأكيد المدينة' })).toBeInTheDocument()
  })

  it('shows the city list with variants, counts, and the reserved system city', async () => {
    window.history.replaceState(null, '', '/admin/cities')
    stubApi(routesFor(ADMIN))
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'المدن' })).toBeInTheDocument()
    const table = await screen.findByRole('table', { name: 'قائمة المدن وأسماؤها البديلة' })
    expect(within(table).getAllByRole('row')).toHaveLength(7)
    expect(table).toHaveTextContent('UNASSIGNED')
    expect(table).toHaveTextContent('نظامية')
    expect(within(table).getByRole('list', { name: 'أسماء بديلة لمدينة الرياض' })).toBeInTheDocument()
    expect(table).toHaveTextContent('٤')
  })

  it('shows users with their cities and active state', async () => {
    window.history.replaceState(null, '', '/admin/users')
    stubApi(routesFor(ADMIN))
    render(<App />)

    expect(await screen.findByRole('heading', { name: 'المستخدمون' })).toBeInTheDocument()
    const table = await screen.findByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
    expect(within(table).getAllByRole('row')).toHaveLength(5)
    expect(table).toHaveTextContent('مدير الدائرة (تجريبي)')
    expect(table).toHaveTextContent('غير نشط')
    expect(table).toHaveTextContent('لا توجد مدن')
    expect(table).toHaveTextContent('city_reader')
  })
})

describe('admin screens outside development', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('say "not available yet" and show no mock data or badge', async () => {
    vi.stubEnv('DEV', false)
    stubApi(routesFor(ADMIN))
    window.history.replaceState(null, '', '/admin/pending')
    render(<App />)

    expect(
      await screen.findByText('قائمة العقود بانتظار المدينة: غير متاح بعد.'),
    ).toBeInTheDocument()
    expect(screen.queryByText(/SYN-/)).not.toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
})
