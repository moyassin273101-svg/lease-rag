// P-23F: the agentic `results` event, `done.ungrounded_numbers` and page-less citations.
// Synthetic data only.
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { App } from '../App'
import { filterChips } from '../components/ChatResults'
import { parseResults } from '../api/chat'
import { formatRiyal } from '../utils/format'
import { json, NO_CONVERSATIONS, stubApi, type Handler } from '../test/stubApi'

const READER = {
  id: 'user-results-test',
  display_name: 'قارئ تجريبي',
  cities: [{ id: 'c-1', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }],
  permissions: ['contract:read'],
}

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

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
    return new Response(body, { headers: { 'Content-Type': 'text/event-stream' } })
  }
}

function row(n: number, extra: Record<string, unknown> = {}) {
  return {
    ref: `c${String(n)}`,
    index: n,
    contract_id: `00000000-0000-4000-8000-${String(n).padStart(12, '0')}`,
    contract_number: `SYN-${String(n).padStart(4, '0')}`,
    city_name: 'الرياض',
    status: 'active',
    start_date: '2024-01-01',
    end_date: '2025-12-31',
    annual_rent: 48000,
    ...extra,
  }
}

const DONE = sse('done', { request_id: 'req-1', ungrounded_numbers: 2 })

function answer(...parts: string[]) {
  stubApi({
    'GET /api/health/live': json({ status: 'ok' }),
    'GET /api/me': json(READER),
    ...NO_CONVERSATIONS,
    'POST /api/chat': stream(parts),
  })
  render(<App />)
}

async function ask(text = 'كم عقدًا ساريًا؟') {
  const input = await screen.findByLabelText('سؤالك')
  await vi.waitFor(() => {
    expect(input).toBeEnabled()
  })
  fireEvent.change(input, { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'إرسال' }))
}

beforeEach(() => {
  window.history.replaceState(null, '', '/chat')
})

afterEach(() => {
  cleanup()
})

describe('chat results (P-19 results event)', () => {
  it('renders a list as a table: links, badges, Arabic dates and riyals, caption, row count', async () => {
    answer(
      sse('results', {
        tool: 'list_contracts',
        rows: [
          row(1),
          row(2, { status: 'expired', annual_rent: null, end_date: null }),
          row(3, { status: 'renewed', annual_rent: 1234.5 }),
        ],
      }),
      sse('delta', { text: 'ثلاثة عقود [1][2][3].' }),
      sse('citations', []),
      DONE,
    )
    await ask()
    const table = await screen.findByRole('table')
    expect(within(table).getByText(/العقود المطابقة: ٣ عقود/)).toBeInTheDocument()
    expect(within(table).getAllByRole('columnheader')).toHaveLength(6)
    expect(within(table).getAllByRole('rowheader')).toHaveLength(3)
    expect(within(table).getByRole('link', { name: 'SYN-0001' })).toHaveAttribute(
      'href',
      '/contracts/00000000-0000-4000-8000-000000000001',
    )
    expect(within(table).getByText('ساري')).toHaveClass('badge--ok')
    expect(within(table).getByText('منتهي')).toHaveClass('badge--down')
    expect(within(table).getByText('منتهي — تم تجديده')).toHaveClass('badge--renewed')
    expect(within(table).getAllByText('١ يناير ٢٠٢٤')).toHaveLength(3)
    expect(within(table).getByText('٤٨٬٠٠٠ ريال')).toBeInTheDocument()
    expect(within(table).getByText('١٬٢٣٤٫٥ ريال')).toBeInTheDocument()
    expect(within(table).getAllByText('—')).toHaveLength(2)
    // The live region announces the number of contracts.
    expect(screen.getByText('٣ عقود', { selector: '.visually-hidden span' })).toBeInTheDocument()
  })

  it('a count shows one highlighted number; a truncated table says how many are shown', async () => {
    const rows = Array.from({ length: 50 }, (_, i) => row(i + 1))
    answer(
      sse('results', { tool: 'count_contracts', rows, summary: { count: 120 } }),
      sse('delta', { text: 'عدد العقود ١٢٠ [1].' }),
      DONE,
    )
    await ask()
    expect(await screen.findByText('١٢٠', { selector: '.chat-result__value' })).toBeInTheDocument()
    expect(screen.getByText('عدد العقود المطابقة')).toBeInTheDocument()
    expect(screen.getByText(/يُعرض أول ٥٠/)).toBeInTheDocument()
    expect(within(screen.getByRole('table')).getAllByRole('rowheader')).toHaveLength(50)
  })

  it('a count over several statuses shows the total and the count of each', async () => {
    const summary = { count: 5, by_status: { active: 3, expired: 2 } }
    const filters = { statuses: ['active', 'expired'] }
    answer(sse('results', { tool: 'count_contracts', rows: [], summary, filters }), DONE)
    await ask()
    expect(await screen.findByText('٥', { selector: '.chat-result__value' })).toBeInTheDocument()
    expect(screen.getByText('ساري: ٣ · منتهي: ٢')).toBeInTheDocument()
    expect(screen.getByText('الحالة: ساري أو منتهي')).toBeInTheDocument()
  })

  it('a count of one status shows the total alone', async () => {
    const summary = { count: 4, by_status: { active: 4 } }
    answer(sse('results', { tool: 'count_contracts', rows: [], summary }), DONE)
    await ask()
    expect(await screen.findByText('٤', { selector: '.chat-result__value' })).toBeInTheDocument()
    expect(document.querySelector('.chat-result__parts')).toBeNull()
  })

  it.each([
    ['counts that do not add up to the total', { count: 5, by_status: { active: 3, expired: 1 } }, undefined],
    ['a count that is not a whole number', { count: 5, by_status: { active: '5' } }, undefined],
    ['no status at all', { count: 0, by_status: {} }, undefined],
    ['both status and statuses', { count: 1 }, { status: 'any', statuses: ['active', 'expired'] }],
    ['one status as a list', { count: 1 }, { statuses: ['active'] }],
    ['a repeated status', { count: 1 }, { statuses: ['active', 'active'] }],
    ['«any» in the list', { count: 1 }, { statuses: ['active', 'any'] }],
  ])('drops a count with %s', async (_name, summary, filters) => {
    const body = filters === undefined ? {} : { filters }
    answer(
      sse('results', { tool: 'count_contracts', rows: [], summary, ...body }),
      sse('delta', { text: 'نص الإجابة [1].' }),
      DONE,
    )
    await ask()
    expect(await screen.findByText('نص الإجابة [1].')).toBeInTheDocument()
    expect(screen.getByText('تعذّر عرض جزء من النتائج.')).toBeInTheDocument()
    expect(document.querySelector('.chat-result__value')).toBeNull()
  })

  it('a status this build does not know is shown as unknown, in the rows, the parts and the filter', async () => {
    const summary = { count: 5, by_status: { active: 3, suspended: 2 } }
    const filters = { statuses: ['active', 'suspended'] }
    const rows = [row(1, { status: 'suspended' }), row(2, { status: 'constructor' })]
    answer(sse('results', { tool: 'count_contracts', rows, summary, filters }), DONE)
    await ask()
    expect(await screen.findByText('ساري: ٣ · حالة غير معروفة: ٢')).toBeInTheDocument()
    expect(screen.getByText('الحالة: ساري أو حالة غير معروفة')).toBeInTheDocument()
    expect(within(screen.getByRole('table')).getAllByText('حالة غير معروفة')).toHaveLength(2)
    expect(screen.queryByText(/suspended/)).not.toBeInTheDocument()
  })

  it('a contract that has not started shows its start date', async () => {
    const rows = [row(1, { status: 'not_started', start_date: '2027-03-01' })]
    answer(sse('results', { tool: 'list_contracts', rows, filters: { status: 'not_started' } }), DONE)
    await ask()
    expect(await screen.findByText('يبدأ في ١ مارس ٢٠٢٧')).toBeInTheDocument()
    expect(screen.getByText('الحالة: لم يبدأ بعد')).toBeInTheDocument()
  })

  it('an aggregate shows the value in riyals with its label', async () => {
    answer(
      sse('results', {
        tool: 'aggregate_rent',
        rows: [row(1)],
        summary: { op: 'avg', value: 52500.25, contracts_with_rent: 7 },
      }),
      sse('delta', { text: 'المتوسط [1].' }),
      DONE,
    )
    await ask()
    expect(await screen.findByText('٥٢٬٥٠٠٫٢٥ ريال')).toBeInTheDocument()
    expect(screen.getByText(/متوسط الإيجار السنوي — من ٧ عقود لها قيمة إيجار/)).toBeInTheDocument()
  })

  it('shows a result after the text streamed before it, and the later text after it', async () => {
    answer(
      sse('delta', { text: 'قبل الجدول [1].' }),
      sse('results', { tool: 'count_contracts', rows: [row(1)], summary: { count: 4 } }),
      sse('delta', { text: 'بعد الجدول [1].' }),
      DONE,
    )
    await ask()
    const before = await screen.findByText('قبل الجدول [1].')
    const after = await screen.findByText('بعد الجدول [1].')
    const figure = screen.getByText('٤')
    expect(before.compareDocumentPosition(figure) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(figure.compareDocumentPosition(after) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it.each([
    ['a field of the wrong kind', sse('results', { tool: 'list_contracts', rows: [row(1, { status: 7 })] })],
    ['data that is not JSON', 'event: results\ndata: {not json\n\n'],
    ['an impossible date', sse('results', { tool: 'list_contracts', rows: [row(1, { start_date: '2024-02-30' })] })],
  ])('drops a result with %s: neutral note, text answer kept', async (_name, bad) => {
    answer(bad, sse('delta', { text: 'نص الإجابة [1].' }), DONE)
    await ask()
    expect(await screen.findByText('نص الإجابة [1].')).toBeInTheDocument()
    expect(screen.getByText('تعذّر عرض جزء من النتائج.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('keeps a valid result, marked incomplete, when the stream breaks before any text', async () => {
    answer(sse('results', { tool: 'count_contracts', rows: [], summary: { count: 4 } }))
    await ask()
    expect(await screen.findByText('٤', { selector: '.chat-result__value' })).toBeInTheDocument()
    expect(await screen.findByRole('alert')).toHaveTextContent('غير مكتمل')
  })

  it('announces each result, also the same count twice', async () => {
    const part = sse('results', { tool: 'count_contracts', rows: [], summary: { count: 3 } })
    answer(part, sse('delta', { text: 'ثلاثة [1].' }), DONE)
    await ask('السؤال الأول')
    await screen.findByText('ثلاثة [1].')
    const first = document.querySelector('.visually-hidden[role="status"] span')
    expect(first).toHaveTextContent('٣ عقود')

    await ask('السؤال الثاني')
    await vi.waitFor(() => {
      expect(screen.getAllByText('ثلاثة [1].')).toHaveLength(2)
    })
    const second = document.querySelector('.visually-hidden[role="status"] span')
    expect(second).toHaveTextContent('٣ عقود')
    // A new node, not the same text left in place: screen readers announce it again.
    expect(second).not.toBe(first)
  })

  it('announces every result of one chunk', async () => {
    answer(
      sse('results', { tool: 'count_contracts', rows: [], summary: { count: 3 } }) +
        sse('results', { tool: 'count_contracts', rows: [], summary: { count: 5 } }),
      DONE,
    )
    await ask()
    await screen.findByText('٥', { selector: '.chat-result__value' })
    const spans = document.querySelectorAll('.visually-hidden[role="status"] span')
    expect([...spans].map((span) => span.textContent.trim())).toEqual(['٣ عقود', '٥ عقود'])
    // Not atomic: a screen reader reads each added result, not the earlier ones again.
    const region = document.querySelector('.visually-hidden[role="status"]')
    expect(region).toHaveAttribute('aria-atomic', 'false')
  })

  it('renders markup in result fields as text, never as HTML', async () => {
    answer(
      sse('results', {
        tool: 'list_contracts',
        rows: [row(1, { city_name: '<img src=x onerror=alert(1)>', contract_number: '<b>SYN</b>' })],
      }),
      DONE,
    )
    await ask()
    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeInTheDocument()
    expect(screen.getByText('<b>SYN</b>')).toBeInTheDocument()
    expect(document.querySelector('.chat-result img, .chat-result b')).toBeNull()
  })

  it.each([
    ['a count', 7],
    ['zero', 0],
    ['a negative number', -1],
    ['a fraction', 1.5],
    ['a list', ['48000']],
    ['a string', 'x'],
    ['null', null],
  ])('ignores done.ungrounded_numbers as %s: answer complete, nothing shown', async (_name, value) => {
    answer(
      sse('delta', { text: 'إجابة [1].' }),
      sse('done', { request_id: 'req-1', ungrounded_numbers: value }),
    )
    await ask()
    expect(await screen.findByText('إجابة [1].')).toBeInTheDocument()
    await vi.waitFor(() => {
      expect(screen.queryByText('▍')).not.toBeInTheDocument()
    })
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText(/48000|٧/)).not.toBeInTheDocument()
  })

  it('a citation without a page opens the contract page, not the panel', async () => {
    answer(
      sse('delta', { text: 'العقد [1].' }),
      sse('citations', [
        {
          contract_id: '00000000-0000-4000-8000-000000000001',
          contract_number: 'SYN-0001',
          city_name: 'الرياض',
          status: 'active',
          page: null,
          snippet: '',
        },
      ]),
      DONE,
    )
    await ask()
    const link = await screen.findByRole('link', { name: 'فتح العقد SYN-0001، ساري' })
    expect(link).toHaveAttribute('href', '/contracts/00000000-0000-4000-8000-000000000001')
    expect(screen.queryByRole('button', { name: /عرض العقد/ })).not.toBeInTheDocument()
  })
})

describe('applied filter chips (F-135)', () => {
  const chipsOf = () =>
    within(screen.getByRole('list', { name: 'المرشحات المطبقة' }))
      .getAllByRole('listitem')
      .map((item) => item.textContent)

  async function showWith(filters: unknown, tool = 'list_contracts') {
    const summary =
      tool === 'count_contracts'
        ? { summary: { count: 1 } }
        : tool === 'aggregate_rent'
          ? { summary: { op: 'max', value: 1000, contracts_with_rent: 1 } }
          : {}
    answer(sse('results', { tool, rows: [row(1)], ...summary, filters }), sse('delta', { text: 'نص [1].' }), DONE)
    await ask()
    await screen.findByText('نص [1].')
  }

  it.each([
    ['active', 'الحالة: ساري'],
    ['expired', 'الحالة: منتهي'],
    ['renewed', 'الحالة: منتهي — تم تجديده'],
    ['any', 'الحالة: الكل'],
  ])('status %s', async (status, text) => {
    await showWith({ status })
    expect(chipsOf()).toEqual([text])
  })

  it('each key, exactly as the server sent it, in Arabic', async () => {
    await showWith({
      status: 'active',
      cities: ['الرياض', 'جدة'],
      start_from: '2024-01-01',
      start_to: '2024-12-31',
      end_from: '2031-01-01',
      end_to: '2032-06-30',
      rent_min: 50000,
      rent_max: 120000.5,
    })
    expect(chipsOf()).toEqual([
      'الحالة: ساري',
      'المدينة: الرياض',
      'المدينة: جدة',
      'تبدأ من 2024-01-01',
      'تبدأ حتى 2024-12-31',
      'تنتهي من 2031-01-01',
      'تنتهي حتى 2032-06-30',
      'الإيجار من ٥٠٬٠٠٠ ريال',
      'الإيجار حتى ١٢٠٬٠٠٠٫٥ ريال',
    ])
  })

  it('an empty city list shows no city chip', async () => {
    await showWith({ status: 'any', cities: [] })
    expect(chipsOf()).toEqual(['الحالة: الكل'])
  })

  it.each([['count_contracts'], ['aggregate_rent']])('chips above a %s result too', async (tool) => {
    await showWith({ status: 'expired', end_to: '2025-01-01' }, tool)
    expect(chipsOf()).toEqual(['الحالة: منتهي', 'تنتهي حتى 2025-01-01'])
  })

  it('no filters in the event, no chips; a markup city stays text', async () => {
    answer(sse('results', { tool: 'list_contracts', rows: [row(1)] }), sse('delta', { text: 'نص [1].' }), DONE)
    await ask()
    await screen.findByText('نص [1].')
    expect(screen.queryByRole('list', { name: 'المرشحات المطبقة' })).not.toBeInTheDocument()
    cleanup()
    await showWith({ status: 'any', cities: ['<b>x</b>'] })
    expect(chipsOf()).toEqual(['الحالة: الكل', 'المدينة: <b>x</b>'])
    expect(document.querySelector('.filter-chip b')).toBeNull()
  })
})

describe('parseResults', () => {
  it('accepts a passage search limited to a city: filters only, no rows', () => {
    const event = {
      tool: 'search_passages',
      rows: [],
      filters: { status: 'any', cities: ['الرياض'] },
    }
    expect(parseResults(event)).toEqual({
      tool: 'search_passages',
      rows: [],
      filters: { status: 'any', cities: ['الرياض'] },
    })
    expect(parseResults({ tool: 'search_passages', rows: [] })).toBeNull()
    expect(parseResults({ ...event, summary: { count: 1 } })).toEqual(parseResults(event))
  })

  it('ignores keys it does not know, in the event, a row, the summary and the filters', () => {
    const event = (more: Record<string, unknown>) => ({
      tool: 'count_contracts',
      rows: [{ ...row(1), ...more }],
      summary: { count: 1, ...more },
      filters: { status: 'any', ...more },
      ...more,
    })
    const read = parseResults(event({ later: 'نص لا يُعرض' }))
    expect(read).not.toBeNull()
    expect(read).toEqual(parseResults(event({})))
  })

  it('rejects too many rows, a count below the rows, unknown tools and ops', () => {
    expect(
      parseResults({ tool: 'list_contracts', rows: Array.from({ length: 51 }, (_, i) => row(i + 1)) }),
    ).toBeNull()
    expect(parseResults({ tool: 'count_contracts', rows: [row(1), row(2)], summary: { count: 1 } })).toBeNull()
    expect(parseResults({ tool: 'drop_tables', rows: [], summary: {} })).toBeNull()
    expect(
      parseResults({
        tool: 'aggregate_rent',
        rows: [],
        summary: { op: 'median', value: 1, contracts_with_rent: 0 },
      }),
    ).toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { contract_id: 'x' })] })).toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { start_date: '1/1/2024' })] })).toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { end_date: '2024-00-10' })] })).toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { end_date: '2023-02-29' })] })).toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { end_date: '2024-02-29' })] })).not.toBeNull()
    expect(parseResults({ tool: 'list_contracts', rows: [row(1, { end_date: '0099-01-01' })] })).not.toBeNull()
    expect(
      parseResults({
        tool: 'aggregate_rent',
        rows: [],
        summary: { op: 'sum', value: null, contracts_with_rent: 0 },
      }),
    ).toEqual({ tool: 'aggregate_rent', rows: [], op: 'sum', value: null, contractsWithRent: 0, filters: null })
  })

  it('accepts the server filters (F-135) and rejects wrong values', () => {
    const ok = { status: 'any', cities: ['الرياض'], end_from: '2031-01-01', rent_min: 1000 }
    expect(parseResults({ tool: 'list_contracts', rows: [row(1)], filters: ok })).toEqual({
      tool: 'list_contracts',
      rows: parseResults({ tool: 'list_contracts', rows: [row(1)] })?.rows,
      filters: { status: 'any', cities: ['الرياض'], endFrom: '2031-01-01', rentMin: 1000 },
    })
    const bad = [
      { status: 7 },
      { status: 'any', end_from: '2031-13-01' },
      { status: 'any', cities: [1] },
      { status: 'any', rent_max: -1 },
      'any',
    ]
    for (const filters of bad) {
      expect(parseResults({ tool: 'list_contracts', rows: [], filters })).toBeNull()
    }
  })

  it('formats riyals', () => {
    expect(formatRiyal(0)).toBe('٠ ريال')
    expect(formatRiyal(1000000)).toBe('١٬٠٠٠٬٠٠٠ ريال')
    expect(formatRiyal(null)).toBe('—')
  })
})

describe('filterChips', () => {
  it('never makes a range chip whose value is empty', () => {
    const chips = filterChips({ status: 'any', cities: ['', ' '], startFrom: '', startTo: '  ', endFrom: '2026-01-01' })
    expect(chips).toEqual(['الحالة: الكل', 'تنتهي من 2026-01-01'])
    expect(chips.some((chip) => /(من|حتى)\s*$/.test(chip))).toBe(false)
  })
})
