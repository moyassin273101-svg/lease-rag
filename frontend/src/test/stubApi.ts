import { vi } from 'vitest'

export type Handler = (init: RequestInit | undefined) => Response | Promise<Response>
export type Routes = Record<string, Handler>

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

/** A response with no body, for 204 and error statuses. */
export const empty =
  (status: number) =>
  (): Response =>
    new Response(null, { status })

/** A JSON response with the given body and status. */
export const json =
  (body: unknown, status = 200) =>
  (): Response =>
    jsonResponse(body, status)

/** The chat page's list of saved conversations, empty (P-24). */
export const NO_CONVERSATIONS: Routes = {
  'GET /api/chat/conversations?limit=20': json({
    items: [],
    next_cursor: null,
    total: 0,
    max_conversations: 200,
  }),
}

/** No contract that has not started: the question behind the upcoming tab, on both lists. */
export const NO_UPCOMING: Routes = {
  'GET /api/contracts?limit=1&view=upcoming': json({ items: [], next_cursor: null }),
  'GET /api/admin/contracts?limit=1&view=upcoming': json({ items: [], next_cursor: null, total: 0 }),
}

export function urlOf(input: RequestInfo | URL): string {
  if (typeof input === 'string') {
    return input
  }
  return input instanceof URL ? input.href : input.url
}

/**
 * Answers by "METHOD path". An unexpected call fails the test instead of passing silently, so a
 * screen cannot quietly reach an endpoint the test did not expect.
 */
export function stubApi(routes: Routes) {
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

export function calls(fetchMock: ReturnType<typeof stubApi>): string[] {
  return fetchMock.mock.calls.map(([input, init]) => {
    const url = urlOf(input)
    return `${init?.method ?? 'GET'} ${url}`
  })
}

/** A PNG answer (page images): a few synthetic bytes, never a real page. */
export const png =
  () =>
  (): Response =>
    new Response(new Uint8Array([0x89, 0x50, 0x4e, 0x47]), {
      status: 200,
      headers: { 'Content-Type': 'image/png' },
    })

/**
 * jsdom has no object URLs: a counter stands in, and every URL made and revoked is recorded so a
 * test can check that none is left behind.
 */
export function stubObjectUrls() {
  const made: string[] = []
  const revoked: string[] = []
  vi.stubGlobal(
    'URL',
    Object.assign(
      class extends URL {},
      {
        createObjectURL: () => {
          const url = `blob:test/${String(made.length + 1)}`
          made.push(url)
          return url
        },
        revokeObjectURL: (url: string) => {
          revoked.push(url)
        },
      },
    ),
  )
  return { made, revoked }
}
