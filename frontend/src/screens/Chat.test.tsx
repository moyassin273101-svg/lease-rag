import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { splitEvents } from '../api/chat'
import { CHAT_MAX_TOTAL_CHARS, CHAT_MAX_TURN_CHARS, CHAT_MAX_TURNS, trimHistory, type ChatTurn } from '../ports/chat'
import { json, NO_CONVERSATIONS, stubApi, urlOf, type Handler } from '../test/stubApi'
import { DO_NOT_SAVE, ENTER_HINT, ENTER_WAITS_HINT, FIRST_ANSWER_HINT, PRIVACY_HINT, RECEIVED } from './ChatScreen'

const LIVE = 'GET /api/health/live'
const ME = 'GET /api/me'
const CHAT = 'POST /api/chat'
const LOGOUT = 'POST /api/auth/logout'

const READER = {
  id: 'user-chat-test',
  display_name: 'قارئ تجريبي',
  cities: [{ id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }],
  permissions: ['contract:read'],
}

const CITATION = {
  contract_id: '00000000-0000-4000-8000-000000002001',
  contract_number: 'SYN-2001',
  city_name: 'الرياض',
  status: 'active',
  page: 4,
  snippet: 'مقتطف تجريبي من الصفحة الرابعة.',
}

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

const DONE = sse('done', { request_id: 'req-1' })

/** A streamed answer; `parts` are sent one by one. */
function stream(parts: readonly string[]): Handler {
  return () => {
    const encoder = new TextEncoder()
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        for (const part of parts) {
          controller.enqueue(encoder.encode(part))
        }
        controller.close()
      },
    })
    return new Response(body, {
      headers: { 'Content-Type': 'text/event-stream', 'X-Request-ID': 'req-1' },
    })
  }
}

/** A stream the test feeds by hand; it ends when the request is aborted. */
function openStream() {
  const encoder = new TextEncoder()
  let feed: ReadableStreamDefaultController<Uint8Array> | null = null
  const handler: Handler = (init) => {
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        feed = controller
        init?.signal?.addEventListener('abort', () => {
          controller.error(new DOMException('aborted', 'AbortError'))
        })
      },
    })
    return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
  }
  return {
    handler,
    send(text: string) {
      feed?.enqueue(encoder.encode(text))
    },
    end() {
      feed?.close()
    },
    drop() {
      feed?.error(new TypeError('network'))
    },
  }
}

function routesFor(me: unknown, chat?: Handler) {
  return {
    [LIVE]: json({ status: 'ok' }),
    [ME]: json(me),
    ...NO_CONVERSATIONS,
    ...(chat === undefined ? {} : { [CHAT]: chat }),
  }
}

async function readyInput(): Promise<HTMLElement> {
  const input = await screen.findByLabelText('سؤالك')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  return input
}

async function ask(text: string) {
  fireEvent.change(await readyInput(), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))
}

/** «لا تحفظ هذه المحادثة»: the chat of before P-24, history included. */
async function doNotSave() {
  await readyInput()
  fireEvent.click(screen.getByRole('checkbox', { name: DO_NOT_SAVE }))
}

function chatBodies(fetchMock: ReturnType<typeof stubApi>): { messages: ChatTurn[] }[] {
  return fetchMock.mock.calls
    .filter(([input, init]) => init?.method === 'POST' && urlOf(input) === '/api/chat')
    .map(([, init]) => JSON.parse(init?.body as string) as { messages: ChatTurn[] })
}

beforeEach(() => {
  window.history.replaceState(null, '', '/chat')
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
})

describe('chat on POST /api/chat', () => {
  it('streams the answer as text and sends the question in the body only', async () => {
    const fetchMock = stubApi(
      routesFor(
        READER,
        stream([sse('delta', { text: 'مدة العقد ' }), sse('delta', { text: 'سنتان [1].' }), sse('citations', [CITATION]), DONE]),
      ),
    )
    render(<App />)
    await ask('ما مدة العقد؟')

    expect(await screen.findByText('مدة العقد سنتان [1].')).toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(chatBodies(fetchMock)).toEqual([
      { messages: [{ role: 'user', content: 'ما مدة العقد؟' }], save: true },
    ])
    for (const [request] of fetchMock.mock.calls) {
      expect(urlOf(request)).not.toContain(encodeURIComponent('ما مدة العقد؟'))
    }
    const init = fetchMock.mock.calls.find(([input]) => urlOf(input) === '/api/chat')?.[1]
    expect(init?.credentials).toBe('same-origin')
  })

  it('renders pieces as they arrive, with a cursor until done', async () => {
    const live = openStream()
    stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال')

    act(() => {
      live.send(sse('delta', { text: 'الجزء الأول' }))
    })
    expect(await screen.findByText('الجزء الأول')).toBeInTheDocument()
    expect(screen.getByText('جارٍ إنشاء الإجابة…')).toBeInTheDocument()
    act(() => {
      live.send(sse('delta', { text: ' والثاني' }))
      live.send(sse('citations', []))
      live.send(DONE)
      live.end()
    })
    expect(await screen.findByText('الجزء الأول والثاني')).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(screen.queryByText('جارٍ إنشاء الإجابة…')).not.toBeInTheDocument()
    })
  })

  it('renders model text containing markup as text, never as HTML', async () => {
    const evil = '<script>window.__x = 1</script><img src=x onerror=alert(1)>'
    stubApi(routesFor(READER, stream([sse('delta', { text: evil }), sse('citations', []), DONE])))
    const { container } = render(<App />)
    await ask('سؤال')

    expect(await screen.findByText(evil)).toBeInTheDocument()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('img:not(.logo)')).toBeNull()
  })

  it('shows the "no information" answer as a normal answer', async () => {
    // The exact sentence of src/lease_rag/chat/grounding.py NO_INFORMATION on main.
    const none = 'لا توجد معلومات كافية في العقود المتاحة لك.'
    stubApi(routesFor(READER, stream([sse('delta', { text: none }), sse('citations', []), DONE])))
    render(<App />)
    await ask('سؤال')

    expect(await screen.findByText(none)).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('opens a citation chip in the page panel, closable with Escape, focus returning', async () => {
    stubApi(routesFor(READER, stream([sse('delta', { text: 'نص [1]' }), sse('citations', [CITATION]), DONE])))
    render(<App />)
    await ask('سؤال')

    const chip = await screen.findByRole('button', { name: 'عرض العقد SYN-2001، ساري، صفحة ٤' })
    fireEvent.click(chip)
    const panel = screen.getByRole('region', { name: 'صفحة العقد' })
    expect(within(panel).getByText('SYN-2001')).toBeInTheDocument()
    expect(within(panel).getByText('الرياض')).toBeInTheDocument()
    expect(within(panel).getByText(CITATION.snippet)).toBeInTheDocument()
    expect(within(panel).getByRole('link', { name: 'فتح العقد' })).toHaveAttribute(
      'href',
      `/contracts/${CITATION.contract_id}`,
    )
    expect(within(panel).getByRole('button', { name: 'إغلاق' })).toHaveFocus()

    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('region', { name: 'صفحة العقد' })).not.toBeInTheDocument()
    expect(chip).toHaveFocus()
  })

  it('closes a panel opened from an answer that is then rejected', async () => {
    const live = openStream()
    stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال')
    act(() => {
      live.send(sse('delta', { text: 'نص [1]' }) + sse('citations', [CITATION]))
    })
    fireEvent.click(await screen.findByRole('button', { name: 'عرض العقد SYN-2001، ساري، صفحة ٤' }))
    expect(screen.getByRole('region', { name: 'صفحة العقد' })).toBeInTheDocument()
    act(() => {
      live.send(sse('done', { request_id: 1 }))
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر إنشاء الإجابة')
    expect(screen.queryByRole('region', { name: 'صفحة العقد' })).not.toBeInTheDocument()
    expect(screen.queryByText(CITATION.snippet)).not.toBeInTheDocument()
  })

  it('says at once that the question was received, claiming no step the server did not report', async () => {
    const live = openStream()
    stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال طويل الانتظار')
    const list = screen.getByRole('list', { name: 'رسائل المحادثة' })
    expect(within(list).getByText('استُلم سؤالك، بانتظار الإجابة…')).toBeInTheDocument()
    // Announced politely by the list's live region; no alert, no "generating" claim yet.
    expect(list.closest('[aria-live]')).toHaveAttribute('aria-live', 'polite')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('جارٍ إنشاء الإجابة…')).not.toBeInTheDocument()
    expect(screen.queryByTestId('chat-elapsed')).not.toBeInTheDocument()

    act(() => {
      live.send(sse('delta', { text: 'أول جزء' }))
    })
    expect(await screen.findByText('أول جزء')).toBeInTheDocument()
    expect(screen.queryByText('استُلم سؤالك، بانتظار الإجابة…')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'إيقاف' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'إلغاء السؤال' })).not.toBeInTheDocument()
  })

  it('shows the elapsed seconds after three seconds, hidden from screen readers', async () => {
    const live = openStream()
    stubApi(routesFor(READER, live.handler))
    render(<App />)
    const sent = Date.now()
    await ask('سؤال')
    const clock = vi.spyOn(Date, 'now').mockReturnValue(sent + 4_500)
    try {
      const elapsed = await screen.findByTestId('chat-elapsed', {}, { timeout: 2_500 })
      expect(elapsed).toHaveTextContent(/مضى [٤٥] ثانية/)
      expect(elapsed).toHaveAttribute('aria-hidden', 'true')
    } finally {
      clock.mockRestore()
    }
  })

  it('cancelling while waiting aborts the request and gives the question back to the input', async () => {
    const live = openStream()
    const fetchMock = stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال سيُلغى')
    fireEvent.click(await screen.findByRole('button', { name: 'إلغاء السؤال' }))

    const init = fetchMock.mock.calls.find(([input]) => urlOf(input) === '/api/chat')?.[1]
    expect(init?.signal?.aborted).toBe(true)
    const input = screen.getByLabelText('سؤالك')
    expect(input).toHaveValue('سؤال سيُلغى')
    expect(input).toHaveFocus()
    await vi.waitFor(() => {
      expect(screen.queryByRole('list', { name: 'رسائل المحادثة' })).not.toBeInTheDocument()
    })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('stops an answer: the request is aborted and the text kept as incomplete', async () => {
    const live = openStream()
    const fetchMock = stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال')

    act(() => {
      live.send(sse('delta', { text: 'بداية' }))
    })
    expect(await screen.findByText('بداية')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'إيقاف' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('أُوقفت الإجابة')
    expect(screen.getByText('بداية')).toBeInTheDocument()
    const init = fetchMock.mock.calls.find(([input]) => urlOf(input) === '/api/chat')?.[1]
    expect(init?.signal?.aborted).toBe(true)
    expect(screen.queryByRole('button', { name: 'إيقاف' })).not.toBeInTheDocument()
  })

  it('keeps the partial text marked incomplete when the connection drops mid-stream', async () => {
    const live = openStream()
    stubApi(routesFor(READER, live.handler))
    render(<App />)
    await ask('سؤال')
    act(() => {
      live.send(sse('delta', { text: 'نص جزئي' }))
    })
    expect(await screen.findByText('نص جزئي')).toBeInTheDocument()
    act(() => {
      live.drop()
    })

    expect(await screen.findByRole('alert')).toHaveTextContent('انقطعت الإجابة؛ النص أعلاه غير مكتمل.')
    expect(screen.getByText('نص جزئي')).toBeInTheDocument()
  })

  it('treats an error event as an incomplete answer with a neutral message', async () => {
    stubApi(
      routesFor(
        READER,
        stream([
          sse('delta', { text: 'نص جزئي' }),
          sse('error', { code: 'timeout', message: 'internal detail', request_id: 'req-9' }),
        ]),
      ),
    )
    render(<App />)
    await ask('سؤال')

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('غير مكتمل')
    expect(alert).toHaveTextContent('req-9')
    expect(screen.queryByText(/internal detail|timeout/)).not.toBeInTheDocument()
  })

  it.each([
    ['a delta without its text', sse('delta', { html: '<b>' })],
    ['a citation without its status', sse('citations', [{ ...CITATION, status: undefined }])],
    ['a delta that is not JSON', 'event: delta\ndata: {not json\n\n'],
    ['a citation with a bad id', sse('citations', [{ ...CITATION, contract_id: '../x' }])],
    ['a citation with a missing field', sse('citations', [{ ...CITATION, snippet: undefined }])],
  ])('renders nothing of an answer with %s', async (_name, bad) => {
    stubApi(routesFor(READER, stream([sse('delta', { text: 'نص سابق' }), bad, DONE])))
    render(<App />)
    await ask('سؤال')

    expect(await screen.findByRole('alert')).toHaveTextContent('تعذّر إنشاء الإجابة')
    expect(screen.queryByText('نص سابق')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /عرض العقد/ })).not.toBeInTheDocument()
  })

  it('ignores unknown events and comments', async () => {
    stubApi(
      routesFor(
        READER,
        stream([': keep-alive\n\n', sse('ping', { any: 1 }), sse('delta', { text: 'نص' }), sse('citations', []), DONE]),
      ),
    )
    render(<App />)
    await ask('سؤال')

    expect(await screen.findByText('نص')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each([
    [403, 'لا يمكن استخدام المحادثة بهذا الحساب.'],
    [422, 'السؤال طويل جدًا. اختصره ثم حاول مرة أخرى.'],
    [429, 'وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد قليل.'],
    [503, 'المساعد غير متاح حالياً.'],
    [500, 'تعذّر إنشاء الإجابة. حاول مرة أخرى.'],
  ])('a %i shows a neutral message that does not echo the question', async (status, text) => {
    const fetchMock = stubApi(routesFor(READER, json({ error: { code: 'x', message: 'detail' } }, status)))
    render(<App />)
    await ask('سؤال سري طويل')

    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.getByRole('alert')).not.toHaveTextContent('سؤال سري طويل')
    expect(screen.queryByText('detail')).not.toBeInTheDocument()
    // No automatic retry.
    expect(chatBodies(fetchMock)).toHaveLength(1)
  })

  it('a 429 with Retry-After says how many seconds, keeps the question, and does not retry', async () => {
    const limited = () =>
      new Response(JSON.stringify({ error: { code: 'too_many_requests', message: 'x' } }), {
        status: 429,
        headers: { 'Content-Type': 'application/json', 'Retry-After': '42' },
      })
    const fetchMock = stubApi(routesFor(READER, limited))
    render(<App />)
    await ask('كم عقدًا ساريًا؟')

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد ٤٢ ثانية',
    )
    await vi.waitFor(() => {
      expect(screen.getByLabelText('سؤالك')).toHaveValue('كم عقدًا ساريًا؟')
    })
    expect(chatBodies(fetchMock)).toHaveLength(1)
  })

  it.each([['soon'], ['0'], ['Wed, 21 Oct 2026 07:28:00 GMT'], ['999999']])(
    'a 429 with an unusable Retry-After (%s) shows the message without a number',
    async (header) => {
      stubApi(
        routesFor(READER, () => new Response('{}', { status: 429, headers: { 'Retry-After': header } })),
      )
      render(<App />)
      await ask('سؤال')
      expect(await screen.findByRole('alert')).toHaveTextContent(
        'وصلت للحد المسموح من الأسئلة، حاول مرة أخرى بعد قليل.',
      )
    },
  )

  it('a 401 returns to the login screen', async () => {
    stubApi(routesFor(READER, json({}, 401)))
    render(<App />)
    await ask('سؤال')

    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })

  it('not saved: sends the earlier complete turns as history, and no save key', async () => {
    let call = 0
    const fetchMock = stubApi(
      routesFor(READER, (init) => {
        call += 1
        return stream([sse('delta', { text: `جواب ${String(call)}` }), sse('citations', []), DONE])(init)
      }),
    )
    render(<App />)
    await doNotSave()
    await ask('الأول')
    expect(await screen.findByText('جواب 1')).toBeInTheDocument()
    await ask('الثاني')
    expect(await screen.findByText('جواب 2')).toBeInTheDocument()

    expect(chatBodies(fetchMock)[1]).toEqual({
      messages: [
        { role: 'user', content: 'الأول' },
        { role: 'assistant', content: 'جواب 1' },
        { role: 'user', content: 'الثاني' },
      ],
    })
  })

  it('not saved: disables the input while two answers are in flight', async () => {
    const first = openStream()
    const second = openStream()
    let call = 0
    stubApi(
      routesFor(READER, (init) => {
        call += 1
        return (call === 1 ? first : second).handler(init)
      }),
    )
    render(<App />)
    await doNotSave()
    await ask('الأول')
    await ask('الثاني')

    await vi.waitFor(() => {
      expect(screen.getByLabelText('سؤالك')).toBeDisabled()
    })
    // Nothing arrived yet: each answer is waiting and offers to cancel the question.
    expect(screen.getAllByRole('button', { name: 'إلغاء السؤال' })).toHaveLength(2)
    act(() => {
      first.send(sse('citations', []) + DONE)
      first.end()
    })
    await vi.waitFor(() => {
      expect(screen.getByLabelText('سؤالك')).toBeEnabled()
    })
  })

  it('keeps no conversation after logout, and stores nothing', async () => {
    stubApi({
      ...routesFor(READER, stream([sse('delta', { text: 'جواب' }), sse('citations', []), DONE])),
      [LOGOUT]: () => new Response(null, { status: 204 }),
    })
    render(<App />)
    await ask('سؤال')
    expect(await screen.findByText('جواب')).toBeInTheDocument()
    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)

    fireEvent.click(screen.getByRole('button', { name: 'تسجيل الخروج' }))
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(screen.queryByText('جواب')).not.toBeInTheDocument()
  })

  it('shows no chat menu or screen without a read permission', async () => {
    stubApi(routesFor({ ...READER, permissions: [] }))
    render(<App />)

    const nav = await screen.findByRole('navigation', { name: 'التنقل الرئيسي' })
    expect(within(nav).queryByRole('link', { name: 'المحادثة' })).not.toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' })).toBeInTheDocument()
  })
})

describe('Enter sends the question', () => {
  const ANSWER = stream([sse('delta', { text: 'جواب' }), sse('citations', []), DONE])

  async function typed(text: string): Promise<HTMLElement> {
    const input = await readyInput()
    fireEvent.change(input, { target: { value: text } })
    return input
  }

  /** Presses the key; true when the browser's own action (a new line) was prevented. */
  function press(input: HTMLElement, init: KeyboardEventInit & { keyCode?: number } = {}): boolean {
    return !fireEvent.keyDown(input, { key: 'Enter', ...init })
  }

  function coarsePointer(matches: boolean) {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: (query: string) => ({
        matches: matches && query === '(pointer: coarse)',
        media: query,
        addEventListener: () => undefined,
        removeEventListener: () => undefined,
      }),
    })
  }

  afterEach(() => {
    Reflect.deleteProperty(window, 'matchMedia')
  })

  it('sends on Enter with no new line, through the same path as the button, focus kept', async () => {
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('  ما مدة العقد؟  ')
    input.focus()

    expect(press(input)).toBe(true)

    expect(await screen.findByText('جواب')).toBeInTheDocument()
    // The same checks as the button: the text is trimmed and the field cleared.
    expect(chatBodies(fetchMock)).toEqual([
      { messages: [{ role: 'user', content: 'ما مدة العقد؟' }], save: true },
    ])
    expect(input).toHaveValue('')
    expect(input).toHaveFocus()
  })

  it('keeps the focus in the field when the button sends', async () => {
    stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('سؤال')
    const button = screen.getByRole('button', { name: 'إرسال' })
    button.focus()
    fireEvent.click(button)

    expect(await screen.findByText('جواب')).toBeInTheDocument()
    expect(input).toHaveFocus()
  })

  it('leaves Shift + Enter to the browser: a new line, nothing sent', async () => {
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('سطر أول')

    expect(press(input, { shiftKey: true })).toBe(false)
    expect(chatBodies(fetchMock)).toEqual([])
    expect(input).toHaveValue('سطر أول')
  })

  it.each([
    ['an IME composition (isComposing)', { isComposing: true }],
    ['an IME composition (keyCode 229)', { keyCode: 229 }],
    ['Ctrl', { ctrlKey: true }],
    ['Alt', { altKey: true }],
    ['Meta', { metaKey: true }],
  ] as const)('does not send during %s, and leaves the key alone', async (_name, init) => {
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('سؤال')

    expect(press(input, init)).toBe(false)
    expect(chatBodies(fetchMock)).toEqual([])
    expect(input).toHaveValue('سؤال')
  })

  it('sends once when the key is held down', async () => {
    const fetchMock = stubApi(routesFor(READER, openStream().handler))
    render(<App />)
    const input = await typed('سؤال')

    press(input)
    expect(press(input, { repeat: true })).toBe(true)
    expect(press(input, { repeat: true })).toBe(true)

    await screen.findByText(RECEIVED)
    expect(chatBodies(fetchMock)).toHaveLength(1)
  })

  it('does not send a repeating key even as the first event the field sees', async () => {
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('سؤال')

    expect(press(input, { repeat: true })).toBe(true)
    expect(chatBodies(fetchMock)).toEqual([])
    expect(input).toHaveValue('سؤال')
  })

  it.each([
    ['empty', ''],
    ['only spaces', '   \n '],
  ])('does not send a text that is %s', async (_name, text) => {
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed(text)

    expect(press(input)).toBe(true)
    expect(chatBodies(fetchMock)).toEqual([])
    expect(screen.queryByRole('list', { name: 'رسائل المحادثة' })).not.toBeInTheDocument()
  })

  it('while an answer is on its way: nothing sent, the text kept, no new line', async () => {
    const first = openStream()
    const fetchMock = stubApi(routesFor(READER, first.handler))
    render(<App />)
    await doNotSave()
    const input = await typed('الأول')
    press(input)
    await screen.findByText(RECEIVED)

    // The hint no longer says that Enter sends.
    expect(screen.getByTestId('chat-enter-hint')).toHaveTextContent(ENTER_WAITS_HINT)
    fireEvent.change(input, { target: { value: 'الثاني' } })
    expect(press(input)).toBe(true)
    expect(chatBodies(fetchMock)).toHaveLength(1)
    expect(input).toHaveValue('الثاني')

    // Once the answer is complete, Enter sends the text that waited.
    act(() => {
      first.send(sse('delta', { text: 'جواب 1' }) + sse('citations', []) + DONE)
      first.end()
    })
    await screen.findByText('جواب 1')
    await vi.waitFor(() => {
      expect(screen.queryByRole('button', { name: 'إيقاف' })).not.toBeInTheDocument()
    })
    expect(screen.getByTestId('chat-enter-hint')).toHaveTextContent(ENTER_HINT)
    press(input)
    await vi.waitFor(() => {
      expect(chatBodies(fetchMock)).toHaveLength(2)
    })
  })

  it('saved: before the first answer neither Enter nor the button sends a second question', async () => {
    const first = openStream()
    const fetchMock = stubApi(routesFor(READER, first.handler))
    render(<App />)
    const input = await typed('الأول')
    press(input)
    await screen.findByText(RECEIVED)

    expect(screen.getByTestId('chat-enter-hint')).toHaveTextContent(FIRST_ANSWER_HINT)
    fireEvent.change(input, { target: { value: 'الثاني' } })
    expect(screen.getByRole('button', { name: 'إرسال' })).toBeDisabled()
    press(input)
    fireEvent.submit(input)
    expect(chatBodies(fetchMock)).toHaveLength(1)
    expect(input).toHaveValue('الثاني')
  })

  async function fillTheLimit() {
    const first = openStream()
    const second = openStream()
    let call = 0
    stubApi(
      routesFor(READER, (init) => {
        call += 1
        return (call === 1 ? first : second).handler(init)
      }),
    )
    render(<App />)
    await doNotSave()
    await ask('الأول')
    await ask('الثاني')
    const input = screen.getByLabelText('سؤالك')
    await vi.waitFor(() => {
      expect(input).toBeDisabled()
    })
    return {
      input,
      finishFirst: () => {
        act(() => {
          first.send(sse('delta', { text: 'جواب 1' }) + sse('citations', []) + DONE)
          first.end()
        })
      },
    }
  }

  it('gives the focus back when a send filled the limit and the field is usable again', async () => {
    const { input, finishFirst } = await fillTheLimit()
    // The disabled field and button cannot hold the focus.
    if (document.activeElement instanceof HTMLElement) {
      document.activeElement.blur()
    }
    finishFirst()

    await vi.waitFor(() => {
      expect(input).toBeEnabled()
    })
    expect(input).toHaveFocus()
  })

  it('leaves the focus where the user put it while the field was disabled', async () => {
    const { input, finishFirst } = await fillTheLimit()
    const elsewhere = screen.getAllByRole('button', { name: 'إلغاء السؤال' })[1]
    elsewhere?.focus()
    finishFirst()

    await vi.waitFor(() => {
      expect(input).toBeEnabled()
    })
    expect(elsewhere).toHaveFocus()
  })

  it('on a touch device Enter makes a new line, the button sends, and the hint leaves Enter out', async () => {
    coarsePointer(true)
    const fetchMock = stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await typed('سؤال')

    expect(screen.queryByTestId('chat-enter-hint')).not.toBeInTheDocument()
    expect(PRIVACY_HINT).toBe('يُرسل نص السؤال في متن الطلب فقط، ولا يُوضع في عنوان الصفحة.')
    expect(input).toHaveAccessibleDescription(PRIVACY_HINT)
    expect(press(input)).toBe(false)
    expect(chatBodies(fetchMock)).toEqual([])

    fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))
    expect(await screen.findByText('جواب')).toBeInTheDocument()
    expect(chatBodies(fetchMock)).toHaveLength(1)
  })

  it('says it in the hint that describes the field, and keeps the send button', async () => {
    coarsePointer(false)
    stubApi(routesFor(READER, ANSWER))
    render(<App />)
    const input = await readyInput()

    expect(screen.getByTestId('chat-enter-hint')).toHaveTextContent(ENTER_HINT)
    expect(ENTER_HINT).toBe('Enter للإرسال، وShift + Enter لسطر جديد.')
    expect(input).toHaveAccessibleDescription(`${ENTER_HINT} ${PRIVACY_HINT}`)
    expect(screen.getByRole('button', { name: 'إرسال' })).toBeInTheDocument()
  })
})

describe('a fixed answer without citations', () => {
  // The exact sentences of src/lease_rag/chat/grounding.py on main.
  it.each([
    ['a greeting', 'أهلًا بك، اسألني عن عقود الإيجار المتاحة لك.'],
    ['out of scope', 'أنا مساعد لعقود الإيجار فقط، ولا أستطيع الإجابة عن هذا السؤال.'],
  ])('%s is plain text: no sources box, no warning', async (_name, sentence) => {
    stubApi(routesFor(READER, stream([sse('delta', { text: sentence }), sse('citations', []), DONE])))
    render(<App />)
    await ask('مرحبا')

    expect(await screen.findByText(sentence)).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(screen.queryByRole('button', { name: 'إيقاف' })).not.toBeInTheDocument()
    })
    const answer = screen.getByText(sentence).closest('li')
    expect(answer).not.toBeNull()
    expect(screen.queryByRole('list', { name: 'مراجع الإجابة' })).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    // Only the role line and the sentence: nothing else is drawn for this answer.
    expect(answer?.children).toHaveLength(2)
  })
})

describe('chat mock', () => {
  it('is used only with VITE_CHAT_MOCK=1 in development, and is labelled', async () => {
    vi.stubEnv('VITE_CHAT_MOCK', '1')
    const fetchMock = stubApi(routesFor(READER))
    render(<App />)
    await ask('سؤال')

    expect(await screen.findByRole('note')).toHaveTextContent('mock')
    expect(await screen.findByRole('button', { name: 'عرض العقد SYN-1001، ساري، صفحة ٤' })).toBeInTheDocument()
    expect(chatBodies(fetchMock)).toHaveLength(0)
  })
})

describe('trimHistory', () => {
  it('keeps at most ten turns, the question last', () => {
    const history: ChatTurn[] = Array.from({ length: 30 }, (_, index) => ({
      role: index % 2 === 0 ? 'user' : 'assistant',
      content: `turn ${String(index)}`,
    }))
    const turns = trimHistory(history, 'last')
    expect(turns).toHaveLength(CHAT_MAX_TURNS)
    expect(turns.at(-1)).toEqual({ role: 'user', content: 'last' })
    expect(turns[0]?.content).toBe('turn 21')
  })

  it('cuts each turn and drops the oldest until the total fits', () => {
    const long = 'ب'.repeat(CHAT_MAX_TURN_CHARS + 500)
    const history: ChatTurn[] = Array.from({ length: 6 }, (_, index) => ({
      role: index % 2 === 0 ? 'user' : 'assistant',
      content: long,
    }))
    const turns = trimHistory(history, 'سؤال')
    const total = turns.reduce((sum, turn) => sum + turn.content.length, 0)
    expect(total).toBeLessThanOrEqual(CHAT_MAX_TOTAL_CHARS)
    expect(turns.every((turn) => turn.content.length <= CHAT_MAX_TURN_CHARS)).toBe(true)
    expect(turns).toHaveLength(4)
    expect(turns.at(-1)?.content).toBe('سؤال')
  })

  it('leaves out empty turns', () => {
    expect(trimHistory([{ role: 'assistant', content: '  ' }], 'س')).toEqual([{ role: 'user', content: 'س' }])
  })
})

describe('splitEvents', () => {
  it('keeps a CR at a chunk end until the next chunk: a split CRLF loses nothing', () => {
    const whole = 'event: delta\r\ndata: {"text":"x"}\r\n\r\n'
    const first = splitEvents('event: delta\r')
    expect(first.events).toEqual([])
    const second = splitEvents(first.rest + '\ndata: {"text":"x"}\r\n\r\n')
    expect(second.events).toEqual(splitEvents(whole).events)
    expect(second.events).toEqual([{ event: 'delta', data: '{"text":"x"}' }])
  })

  it('handles CRLF, multi-line data and an unfinished tail', () => {
    const { events, rest } = splitEvents('event: delta\r\ndata: {"text":\r\ndata: "x"}\r\n\r\nevent: done\ndata: {')
    expect(events).toEqual([{ event: 'delta', data: '{"text":\n"x"}' }])
    expect(rest).toBe('event: done\ndata: {')
  })
})
