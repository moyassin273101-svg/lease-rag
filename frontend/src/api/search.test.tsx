import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { empty, json, stubApi, urlOf } from '../test/stubApi'
import { parseSearchResponse, RealSearchClient } from './search'

const SEARCH = 'POST /api/search'
const ID = '00000000-0000-4000-8000-000000000301'
const READER = {
  id: 'u-1',
  display_name: 'قارئ تجريبي',
  cities: [],
  permissions: ['contract:read'],
}
const BASE = {
  'GET /api/health/live': json({ status: 'ok' }),
  'GET /api/me': json(READER),
}

function result(overrides: Record<string, unknown> = {}) {
  return {
    contract_id: ID,
    contract_number: 'SYN-5001',
    city_name: 'الرياض',
    page: 3,
    snippet: '😀 تجديد العقد',
    highlights: [{ start: 3, end: 8 }],
    status: 'active',
    newer_version_pending: false,
    ...overrides,
  }
}

const OK = { results: [result()], request_id: 'req-1' }

async function searchFor(query: string) {
  render(<App />)
  const input = await screen.findByLabelText('عبارة البحث')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  fireEvent.change(input, { target: { value: query } })
  fireEvent.click(screen.getByRole('button', { name: 'بحث' }))
}

beforeEach(() => {
  vi.stubEnv('VITE_SEARCH_MOCK', '')
  window.history.replaceState(null, '', '/search')
  document.title = 'Lease-RAG'
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
})

describe('RealSearchClient', () => {
  it('posts the query and limit in the JSON body only, same origin with credentials', async () => {
    const fetchMock = stubApi({ [SEARCH]: json(OK) })
    const outcome = await new RealSearchClient().search({
      query: 'تجديد',
      limit: 10,
    })

    expect(outcome.kind).toBe('ok')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [input, init] = fetchMock.mock.calls[0] ?? []
    if (input === undefined) {
      throw new Error('no call')
    }
    expect(urlOf(input)).toBe('/api/search')
    expect(init?.credentials).toBe('same-origin')
    expect(init?.cache).toBe('no-store')
    expect(typeof init?.body).toBe('string')
    expect(JSON.parse(init?.body as string)).toEqual({
      query: 'تجديد',
      limit: 10,
    })
  })

  it('keeps the header request ID when a 200 body is not JSON', async () => {
    stubApi({
      [SEARCH]: () =>
        new Response('not json', { status: 200, headers: { 'X-Request-ID': 'req-bad-json' } }),
    })
    expect(await new RealSearchClient().search({ query: 'x' })).toEqual({
      kind: 'error',
      requestId: 'req-bad-json',
    })
  })

  it('maps 401, 404, 422, 429 and 500 to outcomes', async () => {
    const client = new RealSearchClient()
    stubApi({ [SEARCH]: empty(401) })
    expect(await client.search({ query: 'x' })).toEqual({
      kind: 'unauthorized',
    })
    stubApi({ [SEARCH]: json({ detail: [{ input: 'x' }] }, 422) })
    expect(await client.search({ query: 'x' })).toEqual({ kind: 'invalid' })
    stubApi({ [SEARCH]: empty(429) })
    expect(await client.search({ query: 'x' })).toEqual({ kind: 'limited' })
    stubApi({ [SEARCH]: empty(404) })
    expect(await client.search({ query: 'x' })).toEqual({ kind: 'error' })
    stubApi({ [SEARCH]: json({ error: { request_id: 'req-404' } }, 404) })
    expect(await client.search({ query: 'x' })).toEqual({ kind: 'error', requestId: 'req-404' })
    stubApi({ [SEARCH]: json({ error: { request_id: 'req-500' } }, 500) })
    expect(await client.search({ query: 'x' })).toEqual({
      kind: 'error',
      requestId: 'req-500',
    })
  })
})

describe('parseSearchResponse', () => {
  it('keeps a result whose highlight is out of range; the renderer drops that range', () => {
    const body = { ...OK, results: [result({ highlights: [{ start: -1, end: 2 }] })] }
    expect(parseSearchResponse(body)?.results).toHaveLength(1)
  })

  it('accepts the documented shape', () => {
    expect(parseSearchResponse(OK)).toEqual({
      requestId: 'req-1',
      results: [
        {
          contractId: ID,
          contractNumber: 'SYN-5001',
          status: 'active',
          cityName: 'الرياض',
          page: 3,
          snippet: '😀 تجديد العقد',
          highlights: [{ start: 3, end: 8 }],
          newerVersionPending: false,
        },
      ],
    })
  })

  it.each([
    ['a known code', { status: 'expired' }, 'expired'],
    ['a code this build does not know', { status: 'suspended' }, 'suspended'],
  ])('keeps the result when its status is %s', (_name, change, expected) => {
    const body = { ...OK, results: [result(change)] }
    expect(parseSearchResponse(body)?.results[0]?.status).toBe(expected)
  })

  it.each([
    ['missing', {}],
    ['a string', { newer_version_pending: 'true' }],
    ['a number', { newer_version_pending: 1 }],
    ['null', { newer_version_pending: null }],
  ])('treats a pending flag that is %s as absent, keeping the result', (_name, flag) => {
    const raw: Record<string, unknown> = { ...result(), ...flag }
    if (!('newer_version_pending' in flag)) {
      delete raw['newer_version_pending']
    }
    const body = { ...OK, results: [raw] }
    expect(parseSearchResponse(body)?.results[0]?.newerVersionPending).toBe(false)
  })

  it('carries a pending newer version through to the result', () => {
    const body = { ...OK, results: [result({ newer_version_pending: true })] }
    expect(parseSearchResponse(body)?.results[0]?.newerVersionPending).toBe(true)
  })

  it.each([
    ['not an object', 'x'],
    ['missing results', { request_id: 'r' }],
    ['missing status', { ...OK, results: [result({ status: undefined })] }],
    ['status not a string', { ...OK, results: [result({ status: 3 })] }],
    ['missing result field', { ...OK, results: [{ ...result(), page: undefined }] }],
    ['bad contract id', { ...OK, results: [result({ contract_id: '../admin' })] }],
    ['page not an integer', { ...OK, results: [result({ page: '3' })] }],
    ['snippet not a string', { ...OK, results: [result({ snippet: { html: '<b>' } })] }],
    ['bad highlight', { ...OK, results: [result({ highlights: [{ start: 0.5, end: 2 }] })] }],
  ])('rejects %s', (_name, body) => {
    expect(parseSearchResponse(body)).toBeNull()
  })
})

describe('search answers with keys this build does not know', () => {
  it('are read as if the keys were not there, at every level', () => {
    const body = {
      ...OK,
      total: 1,
      results: [{ ...result({ highlights: [{ start: 3, end: 8, x: 1 }] }), score: 0.9 }],
    }
    expect(parseSearchResponse(body)).toEqual(parseSearchResponse(OK))
  })
})

describe('search screen over the real client', () => {
  it('shows the newer-version notice next to a result that has one, and only there', async () => {
    const second = result({ contract_number: 'SYN-5002', newer_version_pending: true })
    stubApi({ ...BASE, [SEARCH]: json({ ...OK, results: [result(), second] }) })
    await searchFor('تجديد')

    const items = within(await screen.findByRole('list', { name: 'نتائج البحث' })).getAllByRole(
      'listitem',
    )
    expect(within(items[0] as HTMLElement).queryByRole('note')).not.toBeInTheDocument()
    expect(within(items[1] as HTMLElement).getByRole('note')).toHaveTextContent(
      'توجد نسخة أحدث لم تُعالج بعد',
    )
  })

  it('renders results with a link to the detail screen and the page number', async () => {
    const fetchMock = stubApi({ ...BASE, [SEARCH]: json(OK) })
    await searchFor('تجديد')

    const list = await screen.findByRole('list', { name: 'نتائج البحث' })
    const item = within(list).getByRole('listitem')
    expect(within(item).getByRole('link', { name: 'SYN-5001' })).toHaveAttribute(
      'href',
      `/contracts/${ID}`,
    )
    expect(item).toHaveTextContent('صفحة ٣')
    expect(Array.from(item.querySelectorAll('mark'), (mark) => mark.textContent)).toEqual(['تجديد'])
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(window.location.pathname).toBe('/search')
    expect(document.title).toBe('Lease-RAG')
    for (const [request] of fetchMock.mock.calls) {
      expect(decodeURIComponent(urlOf(request))).not.toContain('تجديد')
    }
  })

  it('shows an error, not the data, for a malformed response', async () => {
    stubApi({
      ...BASE,
      [SEARCH]: json({ ...OK, results: [{ ...result(), page: 'x' }] }),
    })
    await searchFor('تجديد')

    expect(await screen.findByText('تعذّر البحث.')).toBeInTheDocument()
    expect(screen.queryByText('SYN-5001')).not.toBeInTheDocument()
  })

  it('says the query is not valid on 422 without echoing it', async () => {
    stubApi({
      ...BASE,
      [SEARCH]: json({ detail: [{ input: 'عبارة سرية' }] }, 422),
    })
    await searchFor('عبارة سرية')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('عبارة البحث غير صالحة.')
    expect(alert).not.toHaveTextContent('سرية')
  })

  it('asks to wait on 429 and does not retry', async () => {
    const fetchMock = stubApi({ ...BASE, [SEARCH]: empty(429) })
    await searchFor('تجديد')

    expect(await screen.findByRole('alert')).toHaveTextContent('حاولت كثيرًا، انتظر قليلًا')
    const searches = fetchMock.mock.calls.filter(([input]) => urlOf(input) === '/api/search')
    expect(searches).toHaveLength(1)
  })

  it('shows the request ID on 500', async () => {
    stubApi({
      ...BASE,
      [SEARCH]: json({ error: { request_id: 'req-500' } }, 500),
    })
    await searchFor('تجديد')

    expect((await screen.findByText('تعذّر البحث.')).parentElement).toHaveTextContent('req-500')
  })

  it('aborts the pending search when the screen unmounts', async () => {
    let signal: AbortSignal | null | undefined
    stubApi({
      ...BASE,
      [SEARCH]: (init) => {
        signal = init?.signal
        return new Promise<Response>(() => undefined)
      },
    })
    await searchFor('تجديد')
    await vi.waitFor(() => {
      expect(signal).toBeDefined()
    })
    cleanup()
    expect(signal?.aborted).toBe(true)
  })

  it('returns to the sign-in screen on 401', async () => {
    let me = 0
    stubApi({
      ...BASE,
      'GET /api/me': () => (me++ === 0 ? json(READER)() : empty(401)()),
      'GET /api/auth/dev-users': json({ users: [] }),
      [SEARCH]: empty(401),
    })
    await searchFor('تجديد')

    await vi.waitFor(() => {
      expect(screen.queryByLabelText('عبارة البحث')).not.toBeInTheDocument()
    })
  })
})
