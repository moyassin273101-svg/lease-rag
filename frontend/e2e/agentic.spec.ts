// P-19 PR-B: the agentic chat's `results` event against a stack started with
// LEASE_LLM_PROVIDER=fake_tools (development and test only). The fake model calls a fixed tool
// for three known questions (src/lease_rag/providers/fake.py, E2E_TOOL_QUESTIONS); the tools run
// for real, under RLS, on the synthetic seed. One scenario per kind of result: list, count,
// aggregate. Skipped unless E2E_CHAT_MODEL=fake_tools.
import { expect, test, userFrom } from './support'

const ORIGIN = { Origin: 'http://127.0.0.1:5173' }
// city_a reads SYN-0001..SYN-0005 (any status); no other city's contract may appear.
const CITY_A = ['SYN-0001', 'SYN-0002', 'SYN-0003', 'SYN-0004', 'SYN-0005']

interface Row {
  readonly ref: string
  readonly index: number
  readonly contract_number: string
  readonly status: string
}
interface Result {
  readonly tool: string
  readonly rows: Row[]
  readonly summary?: Record<string, unknown>
  readonly filters?: Record<string, unknown>
}

function events(body: string): Array<[string, unknown]> {
  return body
    .split('\n\n')
    .filter((block) => block.trim() !== '')
    .map((block) => {
      const lines = Object.fromEntries(
        block.split('\n').map((line) => {
          const at = line.indexOf(': ')
          return [line.slice(0, at), line.slice(at + 2)]
        }),
      )
      return [lines['event'] ?? '', JSON.parse(lines['data'] ?? 'null')]
    })
}

test.describe('P-19: agentic chat results', () => {
  test.skip(process.env['E2E_CHAT_MODEL'] !== 'fake_tools', 'set E2E_CHAT_MODEL=fake_tools')

  async function ask(
    request: import('@playwright/test').APIRequestContext,
    question: string,
  ): Promise<Array<[string, unknown]>> {
    const user = userFrom('E2E_USER_A')
    const login = await request.post('/api/auth/dev-login', {
      headers: ORIGIN,
      data: { username: user },
    })
    expect(login.ok()).toBe(true)
    const response = await request.post('/api/chat', {
      headers: ORIGIN,
      data: { messages: [{ role: 'user', content: question }] },
    })
    expect(response.status()).toBe(200)
    const seen = events(await response.text())
    expect(seen.at(-1)?.[0]).toBe('done')
    return seen
  }

  function results(seen: Array<[string, unknown]>): Result[] {
    return seen.filter(([name]) => name === 'results').map(([, data]) => data as Result)
  }

  test('list: the rows of the caller’s contracts only, each with its citation index', async ({
    request,
  }) => {
    const [list] = results(await ask(request, 'اعرض كل عقودي'))
    expect(list?.tool).toBe('list_contracts')
    const numbers = list?.rows.map((row) => row.contract_number) ?? []
    // The seeded city-A contracts, plus any contract an earlier e2e step registered (SYN-E2E-…,
    // also city A); never a contract of another city.
    expect(numbers.filter((n) => !n.startsWith('SYN-E2E-')).sort()).toEqual(CITY_A)
    for (const row of list?.rows ?? []) {
      expect(row.ref).toBe(`c${String(row.index)}`)
    }
    // F-135: the filters the tool applied, built by the server (status any, nothing else).
    expect(list?.filters).toEqual({ status: 'any' })
  })

  test('count: the summary counts every matching contract', async ({ request }) => {
    const [list] = results(await ask(request, 'اعرض كل عقودي'))
    const [count] = results(await ask(request, 'كم عدد عقودي؟'))
    expect(count?.tool).toBe('count_contracts')
    // Same filters as the list question (status any): the count is every listed contract.
    const total = list?.rows.length ?? -1
    const summary = count?.summary as { count: number; by_status: Record<string, number> }
    expect(summary.count).toBe(total)
    // The count per status comes from the same query and adds up to the total.
    expect(Object.keys(summary.by_status).sort()).toEqual(['active', 'expired', 'not_started', 'renewed'])
    expect(Object.values(summary.by_status).reduce((a, b) => a + b, 0)).toBe(total)
    expect(Object.keys(summary)).toHaveLength(2)
    expect(count?.filters).toEqual({ status: 'any' })
    expect(list?.rows.length ?? 0).toBeGreaterThanOrEqual(CITY_A.length)
  })

  test('aggregate: the operation, the value and the contracts with a rent', async ({ request }) => {
    const seen = await ask(request, 'ما متوسط الإيجار السنوي لعقودي؟')
    const [aggregate] = results(seen)
    expect(aggregate?.tool).toBe('aggregate_rent')
    // The seed has no extracted rents: the value is null over zero contracts with a rent.
    expect(aggregate?.summary).toEqual({ op: 'avg', value: null, contracts_with_rent: 0 })
    const done = seen.at(-1)?.[1] as { ungrounded_numbers: number }
    expect(done.ungrounded_numbers).toBe(0)
  })
})
