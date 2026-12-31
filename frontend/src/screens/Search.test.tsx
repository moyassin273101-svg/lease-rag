import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { MockSearchClient } from '../mocks/search'
import type { SearchOutcome } from '../ports/search'
import { json, stubApi, urlOf } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'

const READER = {
  id: 'u-1',
  display_name: 'قارئ تجريبي',
  cities: [],
  permissions: ['contract:read'],
}

function routesFor(me: unknown) {
  return { [LIVE]: json({ status: 'ok' }), [ME]: json(me) }
}

async function openSearch() {
  render(<App />)
  const input = await screen.findByLabelText('عبارة البحث')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  return input
}

beforeEach(() => {
  // These tests drive the screen through the development mock; src/api/search.test.tsx covers
  // the real client over a stubbed fetch.
  vi.stubEnv('VITE_SEARCH_MOCK', '1')
  window.history.replaceState(null, '', '/search')
  document.title = 'Lease-RAG'
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
})

describe('search screen', () => {
  it('sends the query in the body only: not in the address, history state, or title', async () => {
    const fetchMock = stubApi(routesFor(READER))
    const spy = vi.spyOn(MockSearchClient.prototype, 'search')
    const input = await openSearch()
    const before = { href: window.location.href, state: window.history.state as unknown }

    fireEvent.change(input, { target: { value: '  تجديد العقد  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث' }))

    expect(await screen.findByRole('list', { name: 'نتائج البحث' })).toBeInTheDocument()
    expect(spy).toHaveBeenCalledTimes(1)
    expect(spy.mock.calls[0]?.[0]).toEqual({ query: 'تجديد العقد', limit: 10, status: 'active' })
    expect(window.location.href).toBe(before.href)
    expect(window.history.state).toEqual(before.state)
    expect(document.title).toBe('Lease-RAG')
    for (const [request] of fetchMock.mock.calls) {
      expect(decodeURIComponent(urlOf(request))).not.toContain('تجديد')
    }
  })

  it('limits the query to 500 characters and shows a counter', async () => {
    stubApi(routesFor(READER))
    const input = await openSearch()

    expect(screen.getByText(/٠ \/ ٥٠٠/)).toBeInTheDocument()
    fireEvent.change(input, { target: { value: 'ب'.repeat(600) } })
    expect((input as HTMLInputElement).value).toHaveLength(500)
    expect(input).toHaveAttribute('maxLength', '500')
    expect(screen.getByText(/٥٠٠ \/ ٥٠٠/)).toBeInTheDocument()
  })

  it('allows one request in flight at a time', async () => {
    stubApi(routesFor(READER))
    let finish: (value: SearchOutcome) => void = () => undefined
    const spy = vi.spyOn(MockSearchClient.prototype, 'search').mockImplementation(
      () =>
        new Promise<SearchOutcome>((resolve) => {
          finish = resolve
        }),
    )
    const input = await openSearch()
    fireEvent.change(input, { target: { value: 'تجديد' } })
    const button = screen.getByRole('button', { name: 'بحث' })
    const form = button.closest('form')
    if (form === null) {
      throw new Error('no form')
    }

    fireEvent.submit(form)
    fireEvent.submit(form)
    fireEvent.submit(form)
    expect(spy).toHaveBeenCalledTimes(1)
    expect(button).toBeDisabled()
    expect(screen.getByRole('search').closest('section')).toHaveAttribute('aria-busy', 'true')

    await act(async () => {
      finish({ kind: 'ok', data: { results: [], requestId: null } })
      await Promise.resolve()
    })
    expect(await screen.findByText('لا توجد نتائج.')).toBeInTheDocument()
    expect(button).toBeEnabled()
  })

  it('renders snippets as plain text, never as markup, with highlights at the given offsets', async () => {
    stubApi(routesFor(READER))
    vi.spyOn(MockSearchClient.prototype, 'search').mockResolvedValue({
      kind: 'ok',
      data: {
        requestId: 'r-1',
        results: [
          {
            contractId: '00000000-0000-4000-8000-000000000201',
            contractNumber: 'SYN-4001',
            status: 'active',
            cityName: 'جدة',
            page: 7,
            snippet: 'قبل <script>alert(1)</script> بعد',
            highlights: [
              { start: 4, end: 12 },
              { start: 6, end: 9 }, // overlaps the first: dropped
              { start: 40, end: 99 }, // out of range: dropped
            ],
            newerVersionPending: false,
          },
        ],
      },
    })
    const input = await openSearch()
    fireEvent.change(input, { target: { value: 'script' } })
    fireEvent.click(screen.getByRole('button', { name: 'بحث' }))

    const list = await screen.findByRole('list', { name: 'نتائج البحث' })
    const item = within(list).getByRole('listitem')
    expect(item).toHaveTextContent('قبل <script>alert(1)</script> بعد')
    expect(document.querySelector('.search__snippet script')).toBeNull()
    const marks = item.querySelectorAll('mark')
    expect(Array.from(marks, (mark) => mark.textContent)).toEqual(['<script>'])
    expect(within(item).getByRole('link', { name: 'SYN-4001' })).toHaveAttribute(
      'href',
      '/contracts/00000000-0000-4000-8000-000000000201',
    )
    expect(item).toHaveTextContent('صفحة ٧')
    expect(item).not.toHaveTextContent(/score|درجة/)
    expect(screen.getByText('عدد النتائج: ١')).toBeInTheDocument()
  })

  it('shows the 429 and error states without echoing the query', async () => {
    stubApi(routesFor(READER))
    const spy = vi.spyOn(MockSearchClient.prototype, 'search')
    spy.mockResolvedValueOnce({ kind: 'limited' })
    spy.mockResolvedValueOnce({ kind: 'error', requestId: 'req-42' })
    const input = await openSearch()
    fireEvent.change(input, { target: { value: 'عبارة سرية' } })

    fireEvent.click(screen.getByRole('button', { name: 'بحث' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('حاولت كثيرًا، انتظر قليلًا')

    fireEvent.click(screen.getByRole('button', { name: 'بحث' }))
    const alert = await screen.findByText('تعذّر البحث.')
    expect(alert.parentElement).toHaveTextContent('req-42')
    expect(screen.getAllByRole('alert').map((node) => node.textContent).join(' ')).not.toContain(
      'سرية',
    )
  })

  it('is hidden without a read permission', async () => {
    stubApi(routesFor({ ...READER, permissions: [] }))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).queryByRole('link', { name: 'البحث' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
  })

  it('uses the real client, never the mock, outside development', async () => {
    vi.stubEnv('DEV', false)
    const spy = vi.spyOn(MockSearchClient.prototype, 'search')
    stubApi(routesFor(READER))
    const input = await openSearch()

    expect(screen.queryByText('البحث: غير متاح بعد.')).not.toBeInTheDocument()
    expect(input).toBeEnabled()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(spy).not.toHaveBeenCalled()
  })
})

describe('search screen: the status (bulk-import-design.md, 6.2)', () => {
  const found = (status: string | null) => ({
    contractId: '00000000-0000-4000-8000-000000000201',
    contractNumber: 'SYN-4001',
    status,
    cityName: 'جدة',
    page: 7,
    snippet: 'نص',
    highlights: [],
    newerVersionPending: false,
  })
  const go = () => {
    fireEvent.click(screen.getByRole('button', { name: 'بحث' }))
  }

  it('opens on the current contracts and sends the chosen status', async () => {
    stubApi(routesFor(READER))
    const spy = vi
      .spyOn(MockSearchClient.prototype, 'search')
      .mockResolvedValue({ kind: 'ok', data: { results: [], requestId: null } })
    fireEvent.change(await openSearch(), { target: { value: 'صيانة' } })
    const filter = screen.getByLabelText('حالة العقد')
    expect(filter).toHaveValue('active')
    go()
    expect(await screen.findByText(/شمل البحث العقود بحالة «ساري» فقط/)).toBeInTheDocument()
    fireEvent.change(filter, { target: { value: 'any' } })
    go()
    await vi.waitFor(() => {
      expect(spy.mock.calls.map(([body]) => body.status)).toEqual(['active', 'any'])
    })
    expect(await screen.findByText('لا توجد نتائج.')).toBeInTheDocument()
    expect(screen.queryByText(/شمل البحث/)).not.toBeInTheDocument()
  })

  it.each([
    ['expired', 'منتهي'],
    ['not_started', 'لم يبدأ بعد'],
    ['suspended', 'حالة غير معروفة'],
  ])('shows the status %s on the result', async (status, label) => {
    stubApi(routesFor(READER))
    vi.spyOn(MockSearchClient.prototype, 'search').mockResolvedValue({
      kind: 'ok',
      data: { results: [found(status)], requestId: null },
    })
    fireEvent.change(await openSearch(), { target: { value: 'صيانة' } })
    go()
    const list = await screen.findByRole('list', { name: 'نتائج البحث' })
    expect(within(list).getByText(label, { selector: '.badge' })).toBeInTheDocument()
  })
})
