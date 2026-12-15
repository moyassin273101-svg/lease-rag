import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { json, stubApi, urlOf } from '../test/stubApi'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'

const READER = {
  id: 'user-chat-test',
  display_name: 'قارئ تجريبي',
  cities: [{ id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }],
  permissions: ['contract:read'],
}

function routesFor(me: unknown) {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json(me),
  }
}

/** The input is enabled once the chat port has loaded; typing earlier would be lost. */
async function readyInput(): Promise<HTMLElement> {
  const input = await screen.findByLabelText('سؤالك')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  return input
}

beforeEach(() => {
  window.history.replaceState(null, '', '/chat')
})

afterEach(() => {
  cleanup()
})

describe('chat shell', () => {
  it('is reachable from the menu and marks its mock data', async () => {
    stubApi(routesFor(READER))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).getByRole('link', { name: 'المحادثة' })).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'المحادثة' })).toBeInTheDocument()
    expect(screen.getByRole('note')).toHaveTextContent('mock')
    expect(screen.getByLabelText('سؤالك')).toBeInTheDocument()
  })

  it('sends the question in a request body, never in the address, and streams an answer', async () => {
    const fetchMock = stubApi(routesFor(READER))
    render(<App />)

    const input = await readyInput()
    const submit = screen.getByRole('button', { name: 'إرسال' })
    expect(submit).toBeDisabled()

    fireEvent.change(input, { target: { value: 'ما مدة العقد؟' } })
    fireEvent.click(submit)

    expect(await screen.findByText('ما مدة العقد؟')).toBeInTheDocument()
    expect(await screen.findByText(/تجديد تلقائي/)).toBeInTheDocument()

    // No request carries the typed question: the mock is local, and the real endpoint is a POST.
    for (const [request] of fetchMock.mock.calls) {
      expect(urlOf(request)).not.toContain('مدة')
      expect(urlOf(request)).not.toContain(encodeURIComponent('ما مدة العقد؟'))
    }
  })

  it('renders citations as chips that open a contract page panel, closable with Escape', async () => {
    stubApi(routesFor(READER))
    render(<App />)

    const input = await readyInput()
    fireEvent.change(input, { target: { value: 'أين شرط التجديد؟' } })
    fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))

    const chip = await screen.findByRole('button', {
      name: 'عرض العقد SYN-1001، صفحة ٤',
    })
    fireEvent.click(chip)

    const panel = await screen.findByRole('region', { name: 'صفحة العقد' })
    expect(within(panel).getByText('SYN-1001')).toBeInTheDocument()
    expect(within(panel).getAllByText(/صفحة ٤/).length).toBeGreaterThan(0)
    expect(within(panel).getByRole('note')).toHaveTextContent('mock')
    expect(within(panel).getByRole('button', { name: 'إغلاق' })).toHaveFocus()

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'صفحة العقد' })).not.toBeInTheDocument()
  })

  it('closes the contract page panel with its close button', async () => {
    stubApi(routesFor(READER))
    render(<App />)

    fireEvent.change(await readyInput(), {
      target: { value: 'اعرض الصفحة' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))
    fireEvent.click(await screen.findByRole('button', { name: 'عرض العقد SYN-1004، صفحة ٢' }))

    expect(await screen.findByRole('region', { name: 'صفحة العقد' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'إغلاق' }))
    expect(screen.queryByRole('region', { name: 'صفحة العقد' })).not.toBeInTheDocument()
  })

  it('shows no chat menu or screen without a read permission', async () => {
    stubApi(routesFor({ ...READER, permissions: [] }))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).queryByRole('link', { name: 'المحادثة' })).not.toBeInTheDocument()
    expect(
      await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' }),
    ).toBeInTheDocument()
  })
})

describe('chat shell outside development', () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it('says "not available yet" and disables the input', async () => {
    vi.stubEnv('DEV', false)
    stubApi(routesFor(READER))
    render(<App />)

    expect(await screen.findByText('المحادثة: غير متاح بعد.')).toBeInTheDocument()
    expect(screen.getByLabelText('سؤالك')).toBeDisabled()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })
})
