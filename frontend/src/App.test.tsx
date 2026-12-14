import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { App } from './App'

afterEach(() => {
  cleanup()
})

function stubFetch(implementation: () => Promise<Response>) {
  const fetchMock = vi.fn<typeof fetch>(implementation)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('application shell', () => {
  it('renders the header, the chat placeholder, and the status indicator', async () => {
    stubFetch(() => Promise.resolve(jsonResponse({ status: 'ok' })))
    render(<App />)

    expect(screen.getByRole('banner')).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('مساعد عقود الإيجار')
    expect(screen.getByRole('main')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'المحادثة' })).toHaveTextContent('ستظهر المحادثة هنا.')
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'ok')
    })
  })
})

describe('health indicator', () => {
  it('shows "checking" first, then "ok" when the API is live', async () => {
    const fetchMock = stubFetch(() => Promise.resolve(jsonResponse({ status: 'ok' })))
    render(<App />)

    expect(screen.getByRole('status')).toHaveAttribute('data-state', 'checking')
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'ok')
    })
    expect(screen.getByRole('status')).toHaveTextContent('الخادم متصل')

    // Same-origin path only: no host name, no credentials beyond same-origin, never cached.
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe('/api/health/live')
    expect(init?.cache).toBe('no-store')
    expect(init?.credentials).toBe('same-origin')
  })

  it('shows "down" when the API answers with an error status', async () => {
    stubFetch(() => Promise.resolve(jsonResponse({ error: { code: 'internal_error' } }, 500)))
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
    expect(screen.getByRole('status')).toHaveTextContent('الخادم غير متصل')
  })

  it('shows "down" when the body is not the expected shape', async () => {
    stubFetch(() => Promise.resolve(jsonResponse(['ok'])))
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
  })

  it('shows "down" when the request fails', async () => {
    stubFetch(() => Promise.reject(new TypeError('network error')))
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveAttribute('data-state', 'down')
    })
  })
})
