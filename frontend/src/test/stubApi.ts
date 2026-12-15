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
