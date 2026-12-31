// Saved conversations (P-24): section 9 of docs/design/p24-chat-archive-design.md. Synthetic
// data only.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { parseEnd } from '../api/chat'
import { parseConversation, parseConversations } from '../api/conversations'
import { calls, empty, json, stubApi, urlOf, type Handler, type Routes } from '../test/stubApi'
import {
  ANSWER_NOT_SAVED,
  CONVERSATION_FULL,
  DO_NOT_SAVE,
  HIDDEN_ANSWER,
  IS_NOT_SAVED,
  IS_SAVED,
  NOT_SAVED,
  STARTS_ANOTHER,
  STATUS_IS_CURRENT,
  VALUES_AS_OF,
  WILL_SAVE,
} from './ChatScreen'

const LIST = 'GET /api/chat/conversations?limit=20'
const CHAT = 'POST /api/chat'
const A = '00000000-0000-4000-8000-00000000a001'
const B = '00000000-0000-4000-8000-00000000b001'
const CONTRACT = '00000000-0000-4000-8000-000000002001'
const at = (id: string) => `/api/chat/conversations/${id}`

const READER = {
  id: 'user-archive-test',
  display_name: 'قارئ تجريبي',
  cities: [{ id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }],
  permissions: ['contract:read'],
}

const row = (id: string, title: string) => ({
  id,
  title,
  last_message_at: '2026-12-30T09:00:00Z',
  expires_at: '2027-03-30T09:00:00Z',
  message_count: 2,
})
const list = (items: unknown[], next: string | null = null, total = items.length) => ({
  items,
  next_cursor: next,
  total,
  max_conversations: 200,
})

const ROW = {
  ref: 'c1',
  index: 1,
  contract_id: CONTRACT,
  contract_number: 'SYN-2001',
  city_name: 'الرياض',
  status: 'active',
  start_date: '2025-01-01',
  end_date: null,
  annual_rent: 48000,
}

const DETAIL = {
  id: A,
  title: 'سؤال قديم',
  created_at: '2026-12-28T09:00:00Z',
  last_message_at: '2026-12-28T09:05:00Z',
  expires_at: '2027-03-28T09:05:00Z',
  message_count: 4,
  max_messages: 100,
  messages: [
    { position: 1, role: 'user', content: 'سؤال قديم', created_at: '2026-12-28T09:00:00Z' },
    {
      position: 2,
      role: 'assistant',
      hidden: false,
      content: 'جواب قديم [1]',
      created_at: '2026-12-28T09:00:00Z',
      results: [{ tool: 'list_contracts', rows: [ROW] }],
      citations: [
        { contract_id: CONTRACT, contract_number: 'SYN-2001', city_name: 'الرياض', page: 3, status: 'active' },
      ],
    },
    { position: 3, role: 'user', content: 'سؤال ثان قديم', created_at: '2026-12-28T09:05:00Z' },
    { position: 4, role: 'assistant', hidden: true, created_at: '2026-12-28T09:05:00Z' },
  ],
}

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

function streamOf(text: string): Response {
  return new Response(text, { headers: { 'Content-Type': 'text/event-stream' } })
}

/** A complete answer whose `done` carries `extra`. */
const answer =
  (text: string, extra: Record<string, unknown>): Handler =>
  () =>
    streamOf(
      sse('delta', { text }) +
        sse('citations', []) +
        sse('done', { request_id: 'r', ungrounded_numbers: 0, ...extra }),
    )
const saved = (text: string, id = A) => answer(text, { conversation_id: id, saved: true })

/** Answers one after the other; the last one stays. */
function inTurn(...handlers: Handler[]): Handler {
  let next = 0
  return (init) => {
    const handler = handlers[Math.min(next, handlers.length - 1)]
    next += 1
    if (handler === undefined) {
      throw new Error('no answer')
    }
    return handler(init)
  }
}

/** An answer the test ends by hand; it breaks when the request is aborted. */
function open() {
  const encoder = new TextEncoder()
  let feed: ReadableStreamDefaultController<Uint8Array> | null = null
  const handler: Handler = (init) =>
    new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          feed = controller
          init?.signal?.addEventListener('abort', () => {
            controller.error(new DOMException('aborted', 'AbortError'))
          })
        },
      }),
      { headers: { 'Content-Type': 'text/event-stream' } },
    )
  return {
    handler,
    send: (text: string) => {
      act(() => {
        feed?.enqueue(encoder.encode(text))
      })
    },
  }
}

const conflict = (code: string) => json({ error: { code, message: 'internal detail' } }, 409)

function start(routes: Routes, path = '/chat') {
  window.history.replaceState(null, '', path)
  const fetchMock = stubApi({
    'GET /api/health/live': json({ status: 'ok' }),
    'GET /api/me': json(READER),
    [LIST]: json(list([])),
    ...routes,
  })
  render(<App />)
  return fetchMock
}

async function field(): Promise<HTMLElement> {
  const input = await screen.findByLabelText('سؤالك')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  return input
}

async function ask(text: string) {
  fireEvent.change(await field(), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))
}

const saving = () => screen.getByTestId('chat-saving')
const button = (name: string) => screen.getByRole('button', { name })

function bodies(fetchMock: ReturnType<typeof stubApi>): unknown[] {
  return fetchMock.mock.calls
    .filter(([input]) => urlOf(input) === '/api/chat')
    .map(([, init]) => JSON.parse(init?.body as string) as unknown)
}

const one = (content: string) => [{ role: 'user', content }]

afterEach(() => {
  cleanup()
})

describe('saving a conversation', () => {
  it('is on by default: one question, then only the new one with the ID', async () => {
    const fetchMock = start({
      [CHAT]: inTurn(saved('جواب 1'), saved('جواب 2')),
      [LIST]: inTurn(json(list([])), json(list([row(A, 'الأول')]))),
    })
    await field()
    expect(saving()).toHaveTextContent(WILL_SAVE)
    expect(WILL_SAVE).toContain('٩٠ يومًا من آخر رسالة')
    expect(screen.queryByText(/لا تُحفظ المحادثة/)).not.toBeInTheDocument()

    await ask('الأول')
    expect(await screen.findByText('جواب 1')).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(saving()).toHaveTextContent(IS_SAVED)
    })
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe(`/chat/${A}`)
    })
    expect(await screen.findByRole('link', { name: /الأول/ })).toHaveAttribute('aria-current', 'page')

    await ask('الثاني')
    expect(await screen.findByText('جواب 2')).toBeInTheDocument()
    // The screen keeps the earlier turn; the ID in the address did not read it again.
    expect(screen.getByText('جواب 1')).toBeInTheDocument()
    expect(calls(fetchMock)).not.toContain(`GET ${at(A)}`)
    expect(bodies(fetchMock)).toEqual([
      { messages: one('الأول'), save: true },
      { messages: one('الثاني'), save: true, conversation_id: A },
    ])
  })

  it('«لا تحفظ» before the first question: the request of today, and it says so', async () => {
    const fetchMock = start({ [CHAT]: inTurn(answer('جواب 1', {}), answer('جواب 2', {})) })
    await field()
    fireEvent.click(screen.getByRole('checkbox', { name: DO_NOT_SAVE }))
    expect(saving()).toHaveTextContent(IS_NOT_SAVED)

    await ask('الأول')
    expect(await screen.findByText('جواب 1')).toBeInTheDocument()
    // Chosen before the first question only.
    await vi.waitFor(() => {
      expect(screen.queryByRole('checkbox')).not.toBeInTheDocument()
    })
    await ask('الثاني')
    expect(await screen.findByText('جواب 2')).toBeInTheDocument()
    expect(saving()).toHaveTextContent(IS_NOT_SAVED)
    expect(bodies(fetchMock)).toEqual([
      { messages: one('الأول') },
      { messages: [...one('الأول'), { role: 'assistant', content: 'جواب 1' }, ...one('الثاني')] },
    ])
    expect(window.location.pathname).toBe('/chat')
    expect(calls(fetchMock).filter((call) => call === LIST)).toHaveLength(1)
  })

  it('a second question waits for the ID of a new conversation, then goes with it', async () => {
    const first = open()
    const fetchMock = start({ [CHAT]: inTurn(first.handler, saved('جواب 2')) })
    await ask('الأول')
    first.send(sse('delta', { text: 'جواب' }))
    await screen.findByText('جواب')
    const input = await field()
    fireEvent.change(input, { target: { value: 'الثاني' } })
    expect(button('إرسال')).toBeDisabled()
    fireEvent.submit(input)
    expect(bodies(fetchMock)).toHaveLength(1)

    first.send(sse('citations', []) + sse('done', { request_id: 'r', conversation_id: A, saved: true }))
    await vi.waitFor(() => {
      expect(button('إرسال')).toBeEnabled()
    })
    fireEvent.click(button('إرسال'))
    expect(await screen.findByText('جواب 2')).toBeInTheDocument()
    expect(bodies(fetchMock)[1]).toEqual({ messages: one('الثاني'), save: true, conversation_id: A })
  })

  it('saved false keeps the screen, says so, and the next question starts another', async () => {
    const fetchMock = start({
      [CHAT]: inTurn(saved('جواب 1'), answer('جواب 2', { saved: false }), saved('جواب 3', B)),
    })
    await ask('الأول')
    await screen.findByText('جواب 1')
    await ask('الثاني')
    expect(await screen.findByText(NOT_SAVED)).toBeInTheDocument()
    expect(saving()).toHaveTextContent(STARTS_ANOTHER)
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe('/chat')
    })
    await ask('الثالث')
    expect(await screen.findByText('جواب 3')).toBeInTheDocument()
    expect(screen.getByText('جواب 1')).toBeInTheDocument()
    expect(screen.getByText('جواب 2')).toBeInTheDocument()
    expect(bodies(fetchMock)[2]).toEqual({ messages: one('الثالث'), save: true })
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe(`/chat/${B}`)
    })
  })

  it('an earlier answer that is saved late does not tie the page to the conversation it left', async () => {
    const early = open()
    const late = open()
    const fetchMock = start({
      [CHAT]: inTurn(saved('جواب 1'), early.handler, late.handler, saved('جواب 4', B)),
    })
    await ask('الأول')
    await screen.findByText('جواب 1')
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe(`/chat/${A}`)
    })
    await ask('الثاني')
    await ask('الثالث')
    late.send(
      sse('delta', { text: 'جواب 3' }) + sse('citations', []) + sse('done', { request_id: 'r', saved: false }),
    )
    expect(await screen.findByText(NOT_SAVED)).toBeInTheDocument()
    early.send(
      sse('delta', { text: 'جواب 2' }) +
        sse('citations', []) +
        sse('done', { request_id: 'r', conversation_id: A, saved: true }),
    )
    expect(await screen.findByText('جواب 2')).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(screen.queryByRole('button', { name: 'إيقاف' })).not.toBeInTheDocument()
    })
    expect(saving()).toHaveTextContent(STARTS_ANOTHER)
    await ask('الرابع')
    await screen.findByText('جواب 4')
    expect(bodies(fetchMock)[3]).toEqual({ messages: one('الرابع'), save: true })
  })

  it('a greeting that starts no conversation shows nothing and keeps the choice open', async () => {
    const fetchMock = start({ [CHAT]: inTurn(answer('أهلًا بك', {}), saved('جواب')) })
    await ask('مرحبا')
    const text = await screen.findByText('أهلًا بك')
    await vi.waitFor(() => {
      expect(screen.getByRole('checkbox', { name: DO_NOT_SAVE })).toBeEnabled()
    })
    expect(text.closest('li')?.children).toHaveLength(2)
    expect(saving()).toHaveTextContent(WILL_SAVE)
    await ask('سؤال')
    await screen.findByText('جواب')
    expect(bodies(fetchMock)[1]).toEqual({ messages: one('سؤال'), save: true })
  })

  it.each([
    ['a stopped', null],
    ['a failed', sse('error', { code: 'timeout', message: 'x', request_id: 'r' })],
  ])('%s answer is not shown as saved', async (_name, end) => {
    const live = open()
    start({ [CHAT]: live.handler })
    await ask('سؤال')
    live.send(sse('delta', { text: 'بداية' }))
    await screen.findByText('بداية')
    if (end === null) {
      fireEvent.click(button('إيقاف'))
    } else {
      live.send(end)
    }
    expect(await screen.findByText(ANSWER_NOT_SAVED)).toBeInTheDocument()
    expect(saving()).toHaveTextContent(WILL_SAVE)
    expect(window.location.pathname).toBe('/chat')
  })

  it('409 conversation_limit: its text, the question back, and saving can be turned off', async () => {
    const fetchMock = start({ [CHAT]: inTurn(conflict('conversation_limit'), answer('جواب', {})) })
    await ask('سؤال')
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'بلغت الحد الأقصى للمحادثات المحفوظة. احذف محادثة أو لا تحفظ هذه المحادثة',
    )
    expect(screen.queryByText('internal detail')).not.toBeInTheDocument()
    expect(await field()).toHaveValue('سؤال')
    fireEvent.click(screen.getByRole('checkbox', { name: DO_NOT_SAVE }))
    fireEvent.click(button('إرسال'))
    expect(await screen.findByText('جواب')).toBeInTheDocument()
    expect(bodies(fetchMock)[1]).toEqual({ messages: one('سؤال') })
  })

  it('409 conversation_full: its text, and a new conversation takes the question along', async () => {
    const fetchMock = start({
      [CHAT]: inTurn(saved('جواب 1'), conflict('conversation_full'), saved('جواب 3', B)),
    })
    await ask('الأول')
    await screen.findByText('جواب 1')
    await ask('الثاني')
    expect(await screen.findByText(CONVERSATION_FULL)).toHaveAttribute('role', 'alert')
    expect(button('إرسال')).toBeDisabled()
    fireEvent.click(button('ابدأ محادثة جديدة'))
    const input = await field()
    expect(input).toHaveValue('الثاني')
    expect(input).toHaveFocus()
    expect(screen.queryByText('جواب 1')).not.toBeInTheDocument()
    fireEvent.click(button('إرسال'))
    await screen.findByText('جواب 3')
    expect(bodies(fetchMock)[2]).toEqual({ messages: one('الثاني'), save: true })
  })

  it('404 on a question: the ID is dropped, the screen and the question stay', async () => {
    const fetchMock = start({
      [CHAT]: inTurn(saved('جواب 1'), json({ error: { code: 'not_found' } }, 404), saved('جواب 3', B)),
    })
    await ask('الأول')
    await screen.findByText('جواب 1')
    await ask('الثاني')
    expect(await screen.findByRole('alert')).toHaveTextContent('هذه المحادثة لم تعد موجودة')
    expect(screen.getByText('جواب 1')).toBeInTheDocument()
    expect(await field()).toHaveValue('الثاني')
    fireEvent.click(button('إرسال'))
    await screen.findByText('جواب 3')
    expect(bodies(fetchMock)[2]).toEqual({ messages: one('الثاني'), save: true })
  })
})

describe('the list of saved conversations', () => {
  it('shows an empty list as such, and more pages without a double', async () => {
    const fetchMock = start({
      [LIST]: json(list([row(A, 'محادثة أ')], 'next-1', 2)),
      'GET /api/chat/conversations?limit=20&cursor=next-1': json(
        list([row(A, 'محادثة أ'), row(B, 'محادثة ب')], null, 2),
      ),
    })
    fireEvent.click(await screen.findByRole('button', { name: 'عرض المزيد' }))
    const added = await screen.findByRole('link', { name: /محادثة ب/ })
    expect(added).toHaveFocus()
    expect(screen.getAllByRole('link', { name: /محادثة أ/ })).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'عرض المزيد' })).not.toBeInTheDocument()
    expect(screen.getByText('٢ من ٢٠٠')).toBeInTheDocument()
    expect(calls(fetchMock)).toContain('GET /api/chat/conversations?limit=20&cursor=next-1')
    cleanup()

    start({})
    expect(await screen.findByText('لا توجد محادثات محفوظة.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'حذف كل المحادثات' })).not.toBeInTheDocument()
  })

  it('«عرض المزيد» waits while the list is read again, so an old page never replaces the new list', async () => {
    let finish: (response: Response) => void = () => undefined
    const refreshed = new Promise<Response>((resolve) => {
      finish = resolve
    })
    const fetchMock = start({
      [LIST]: inTurn(json(list([row(B, 'محادثة ب')], 'old', 2)), () => refreshed),
      [CHAT]: saved('جواب'),
    })
    expect(await screen.findByRole('button', { name: 'عرض المزيد' })).toBeEnabled()
    await ask('سؤال جديد')
    await screen.findByText('جواب')
    await vi.waitFor(() => {
      expect(calls(fetchMock).filter((call) => call === LIST)).toHaveLength(2)
    })
    expect(button('عرض المزيد')).toBeDisabled()

    await act(async () => {
      finish(Response.json(list([row(A, 'سؤال جديد'), row(B, 'محادثة ب')], 'new', 3)))
      await refreshed
    })
    expect(await screen.findByRole('link', { name: /سؤال جديد/ })).toBeInTheDocument()
    expect(button('عرض المزيد')).toBeEnabled()
  })

  it.each([
    [429, 'طلبات كثيرة. حاول تحميل المحادثات مرة أخرى بعد قليل.'],
    [500, 'تعذّر تحميل المحادثات المحفوظة.'],
  ])('a %i has its own text, can be tried again, and the chat still works', async (status, text) => {
    start({ [LIST]: inTurn(empty(status), json(list([row(A, 'محادثة أ')]))) })
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(await field()).toBeEnabled()
    fireEvent.click(button('إعادة تحميل القائمة'))
    expect(await screen.findByRole('link', { name: /محادثة أ/ })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it.each([[LIST], [`GET ${at(A)}`]])('a 401 on %s returns to the login screen', async (route) => {
    start({ [`GET ${at(A)}`]: json(DETAIL), [route]: empty(401) }, `/chat/${A}`)
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
  })

  it('opens and closes with its button; Escape closes it and returns the focus', async () => {
    start({ [LIST]: json(list([row(A, 'محادثة أ')])) })
    const link = await screen.findByRole('link', { name: /محادثة أ/ })
    const toggle = button('عرض القائمة')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(link, { key: 'Escape' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(toggle).toHaveFocus()
  })

  it('deletes the open conversation after a confirmation, and clears it from the screen', async () => {
    const fetchMock = start(
      {
        [LIST]: inTurn(json(list([row(A, 'محادثة أ'), row(B, 'محادثة ب')])), json(list([row(B, 'محادثة ب')]))),
        [`GET ${at(A)}`]: json(DETAIL),
        [`DELETE ${at(A)}`]: empty(204),
      },
      `/chat/${A}`,
    )
    await screen.findByText('جواب قديم [1]')
    const remove = await screen.findByRole('button', { name: 'حذف المحادثة: محادثة أ' })
    fireEvent.click(remove)
    fireEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'إلغاء' }))
    expect(button('حذف المحادثة: محادثة أ')).toHaveFocus()
    expect(calls(fetchMock)).not.toContain(`DELETE ${at(A)}`)

    fireEvent.click(button('حذف المحادثة: محادثة أ'))
    fireEvent.click(button('نعم، احذف'))
    expect(await screen.findByText('حُذفت المحادثة.')).toHaveFocus()
    expect(screen.queryByText('جواب قديم [1]')).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /محادثة أ/ })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: /محادثة ب/ })).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(window.location.pathname).toBe('/chat')
    })
  })

  it('deletes another conversation and leaves the open one alone', async () => {
    start(
      {
        [LIST]: inTurn(json(list([row(A, 'محادثة أ'), row(B, 'محادثة ب')])), json(list([row(A, 'محادثة أ')]))),
        [`GET ${at(A)}`]: json(DETAIL),
        // Deleted before, in another window: gone either way.
        [`DELETE ${at(B)}`]: empty(404),
      },
      `/chat/${A}`,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'حذف المحادثة: محادثة ب' }))
    fireEvent.click(button('نعم، احذف'))
    expect(await screen.findByText('المحادثة غير موجودة أو حُذفت من قبل.')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /محادثة ب/ })).not.toBeInTheDocument()
    expect(screen.getByText('جواب قديم [1]')).toBeInTheDocument()
    expect(window.location.pathname).toBe(`/chat/${A}`)
  })

  it('deletes all only after the confirmation; a refusal deletes nothing on the screen', async () => {
    const fetchMock = start(
      {
        [LIST]: inTurn(json(list([row(A, 'محادثة أ')])), json(list([]))),
        [`GET ${at(A)}`]: json(DETAIL),
        'DELETE /api/chat/conversations': inTurn(empty(429), json({ deleted: 1 })),
      },
      `/chat/${A}`,
    )
    await screen.findByText('جواب قديم [1]')
    fireEvent.click(await screen.findByRole('button', { name: 'حذف كل المحادثات' }))
    expect(calls(fetchMock)).not.toContain('DELETE /api/chat/conversations')
    fireEvent.click(button('نعم، احذف الكل'))
    expect(await screen.findByRole('alert')).toHaveTextContent('لم يُحذف شيء')
    expect(screen.getByRole('link', { name: /محادثة أ/ })).toBeInTheDocument()

    fireEvent.click(button('حذف كل المحادثات'))
    fireEvent.click(button('نعم، احذف الكل'))
    expect(await screen.findByText('حُذفت كل المحادثات المحفوظة.')).toBeInTheDocument()
    expect(await screen.findByText('لا توجد محادثات محفوظة.')).toBeInTheDocument()
    expect(screen.queryByText('جواب قديم [1]')).not.toBeInTheDocument()
  })
})

describe('reopening a conversation', () => {
  it('shows the status of each source as it is now, and says so', async () => {
    const [question, old] = DETAIL.messages
    const source = { contract_id: CONTRACT, contract_number: 'SYN-2001', city_name: 'الرياض' }
    const citations = [
      { ...source, page: 3, status: 'expired' },
      { ...source, page: null, status: 'suspended' },
    ]
    window.history.replaceState(null, '', `/chat/${A}`)
    stubApi({
      'GET /api/health/live': json({ status: 'ok' }),
      'GET /api/me': json(READER),
      [LIST]: json(list([row(A, 'سؤال قديم')])),
      [`GET ${at(A)}`]: json({ ...DETAIL, message_count: 2, messages: [question, { ...old, citations }] }),
    })
    render(<App />)
    const chip = await screen.findByRole('button', { name: 'عرض العقد SYN-2001، منتهي، صفحة ٣' })
    expect(within(chip).getByText('منتهي')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'فتح العقد SYN-2001، حالة غير معروفة' })).toBeInTheDocument()
    expect(screen.getByText(new RegExp(STATUS_IS_CURRENT))).toBeInTheDocument()
  })

  it('shows the date of the values, citations without a snippet, and only a sentence for a hidden answer', async () => {
    const fetchMock = start({
      [LIST]: json(list([row(A, 'سؤال قديم')])),
      [`GET ${at(A)}`]: json(DETAIL),
      [CHAT]: saved('جواب جديد'),
    })
    fireEvent.click(await screen.findByRole('link', { name: /سؤال قديم/ }))
    expect(await screen.findByText('جواب قديم [1]')).toBeInTheDocument()
    expect(window.location.pathname).toBe(`/chat/${A}`)
    expect(screen.getByRole('heading', { name: 'المحادثة' })).toHaveFocus()
    expect(screen.getByRole('table')).toHaveTextContent('SYN-2001')
    expect(screen.getAllByText(new RegExp(VALUES_AS_OF))).toHaveLength(1)
    expect(screen.getByText(`${VALUES_AS_OF}: ٢٨ ديسمبر ٢٠٢٦ — ${STATUS_IS_CURRENT}`)).toBeInTheDocument()
    // The role line and the sentence, nothing else.
    const hidden = screen.getByText(HIDDEN_ANSWER)
    expect(hidden.closest('li')?.children).toHaveLength(2)

    fireEvent.click(button('عرض العقد SYN-2001، ساري، صفحة ٣'))
    const panel = screen.getByRole('region', { name: 'صفحة العقد' })
    expect(within(panel).getByRole('link', { name: 'فتح العقد' })).toHaveAttribute(
      'href',
      `/contracts/${CONTRACT}`,
    )
    expect(panel.querySelector('.contract-panel__text')).toBeNull()

    expect(saving()).toHaveTextContent(IS_SAVED)
    await ask('متابعة')
    await screen.findByText('جواب جديد')
    expect(bodies(fetchMock)).toEqual([
      { messages: one('متابعة'), save: true, conversation_id: A },
    ])
  })

  it('a full conversation takes no question', async () => {
    start({ [`GET ${at(A)}`]: json({ ...DETAIL, message_count: 99 }) }, `/chat/${A}`)
    expect(await screen.findByText(CONVERSATION_FULL)).toBeInTheDocument()
    expect(await screen.findByLabelText('سؤالك')).toHaveAttribute('readonly')
    fireEvent.click(button('ابدأ محادثة جديدة'))
    expect(await screen.findByText('اكتب سؤالًا عن العقود التي تستطيع رؤيتها.')).toBeInTheDocument()
  })

  it.each([
    [404, 'هذه المحادثة غير موجودة أو حُذفت.', 'ابدأ محادثة جديدة'],
    [429, 'طلبات كثيرة. حاول فتح المحادثة مرة أخرى بعد قليل.', 'إعادة المحاولة'],
    [500, 'تعذّر فتح المحادثة.', 'إعادة المحاولة'],
  ])('a %i has its own text and a way on', async (status, text, action) => {
    start({ [`GET ${at(A)}`]: inTurn(empty(status), json(DETAIL)) }, `/chat/${A}`)
    expect(await screen.findByRole('alert')).toHaveTextContent(text)
    expect(screen.queryByLabelText('سؤالك')).not.toBeInTheDocument()
    fireEvent.click(button(action))
    if (status === 404) {
      expect(await field()).toHaveFocus()
      await vi.waitFor(() => {
        expect(window.location.pathname).toBe('/chat')
      })
    } else {
      expect(await screen.findByText('جواب قديم [1]')).toBeInTheDocument()
    }
  })

  it('an ID that is not one is never sent', async () => {
    const fetchMock = start({}, '/chat/not-an-id')
    expect(await screen.findByRole('alert')).toHaveTextContent('هذه المحادثة غير موجودة')
    expect(calls(fetchMock).filter((call) => call.includes('not-an-id'))).toEqual([])
  })

  it('an answer on its way is dropped when another conversation is opened', async () => {
    const live = open()
    const fetchMock = start({
      [LIST]: json(list([row(A, 'سؤال قديم')])),
      [`GET ${at(A)}`]: json(DETAIL),
      [CHAT]: live.handler,
    })
    await ask('سؤال آخر')
    fireEvent.click(await screen.findByRole('link', { name: /سؤال قديم/ }))
    await screen.findByText('جواب قديم [1]')
    const sent = fetchMock.mock.calls.find(([input]) => urlOf(input) === '/api/chat')?.[1]
    expect(sent?.signal?.aborted).toBe(true)
    expect(screen.queryByText('سؤال آخر')).not.toBeInTheDocument()
    expect(window.location.pathname).toBe(`/chat/${A}`)
  })
})

describe('privacy', () => {
  const output = ['log', 'info', 'warn', 'error', 'debug'] as const
  beforeEach(() => {
    window.localStorage.clear()
    window.sessionStorage.clear()
  })

  it('nothing in storage, the console or an address; logout clears the page', async () => {
    const spies = output.map((name) => vi.spyOn(console, name))
    const fetchMock = start({
      [LIST]: json(list([row(A, 'سؤال قديم')])),
      [`GET ${at(A)}`]: json(DETAIL),
      [CHAT]: saved('جواب جديد'),
      'POST /api/auth/logout': empty(204),
    })
    fireEvent.click(await screen.findByRole('link', { name: /سؤال قديم/ }))
    await screen.findByText('جواب قديم [1]')
    await ask('متابعة')
    await screen.findByText('جواب جديد')

    expect(window.localStorage.length).toBe(0)
    expect(window.sessionStorage.length).toBe(0)
    for (const spy of spies) {
      expect(spy).not.toHaveBeenCalled()
    }
    for (const address of [window.location.href, ...calls(fetchMock)]) {
      expect(decodeURIComponent(address)).not.toMatch(/سؤال|متابعة|جواب/)
    }
    expect(document.title).not.toMatch(/سؤال|متابعة/)

    fireEvent.click(button('تسجيل الخروج'))
    expect(await screen.findByRole('heading', { name: 'تسجيل الدخول' })).toBeInTheDocument()
    expect(document.body.textContent).not.toMatch(/سؤال قديم|جواب|متابعة/)
  })
})

describe('parsers', () => {
  it.each([
    [{ request_id: 'r', saved: true }],
    [{ request_id: 'r', saved: true, conversation_id: '../x' }],
    [{ request_id: 'r', saved: false, conversation_id: A }],
    [{ request_id: 'r', conversation_id: A }],
    [{ request_id: 'r', saved: 'yes' }],
  ])('refuses the done event %o', (data) => {
    expect(parseEnd('done', data)).toBeNull()
  })

  it('never passes on what came with a hidden answer', () => {
    const parsed = parseConversation(
      { ...DETAIL, messages: [{ ...DETAIL.messages[1], hidden: true }] },
      () => null,
    )
    expect(parsed?.messages).toEqual([{ role: 'assistant', hidden: true }])
  })

  it('refuses a malformed conversation or list', () => {
    const only = (message: unknown) =>
      parseConversation({ ...DETAIL, messages: [message] }, () => null)
    expect(only({ ...DETAIL.messages[1], hidden: undefined })).toBeNull()
    expect(only({ ...DETAIL.messages[1], citations: undefined })).toBeNull()
    expect(only({ ...DETAIL.messages[0], created_at: 'yesterday' })).toBeNull()
    expect(only({ ...DETAIL.messages[0], role: 'system' })).toBeNull()
    expect(parseConversations(list([row('x', 'ع')]))).toBeNull()
    expect(parseConversations({ ...list([]), total: undefined })).toBeNull()
  })
})
