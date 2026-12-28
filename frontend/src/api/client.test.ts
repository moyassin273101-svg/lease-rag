// An answer whose body is not read must be ended: a browser keeps such a request open, with its
// connection, after the screen has already shown its message.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { request, requestImage } from './client'

function answer(status: number, body: string, type = 'application/json'): Response {
  return new Response(body, { status, headers: { 'Content-Type': type, 'X-Request-ID': 'req-1' } })
}

function stub(response: Response): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(response)),
  )
}

/** True once the body can no longer be read: it was read to the end or cancelled. */
function ended(response: Response): boolean {
  return response.bodyUsed
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('unread answers are ended', () => {
  it.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [429, 'limited'],
    [404, 'notFound'],
    [500, 'error'],
  ] as const)('a %i whose body is not needed is ended', async (status, kind) => {
    const response = answer(status, '{"error":{"code":"x","message":"m","request_id":"req-1"}}')
    stub(response)
    const result = await request('/anything', () => null)
    expect(result.kind).toBe(kind)
    expect(ended(response)).toBe(true)
  })

  it('a body that was read is left alone', async () => {
    const response = answer(200, '{"ok":true}')
    stub(response)
    const result = await request('/anything', (body) => body)
    expect(result).toEqual({ kind: 'ok', data: { ok: true } })
    expect(ended(response)).toBe(true)
  })

  it('a refused picture is cancelled too', async () => {
    const response = answer(429, '{"error":{"code":"too_many_requests"}}')
    stub(response)
    expect(await requestImage('/contracts/x/pages/1/image')).toEqual({ kind: 'limited' })
    expect(ended(response)).toBe(true)
  })

  it('an answer without a body does not break the call', async () => {
    stub(new Response(null, { status: 403 }))
    expect(await request('/anything', () => null)).toEqual({ kind: 'forbidden' })
  })
})
