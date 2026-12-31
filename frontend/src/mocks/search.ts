// Development-only stand-in for `POST /api/search` (docs/design/frontend-api-needs.md §9).
// Loaded through src/ports/search.ts only when `import.meta.env.DEV` is true; never in `dist/`.
// Every value is synthetic (CLAUDE.md rule 15). One snippet deliberately contains markup, to show
// that snippets are rendered as text and never as HTML.
import type {
  Highlight,
  SearchClient,
  SearchOutcome,
  SearchRequest,
  SearchResult,
} from '../ports/search'

interface MockEntry {
  readonly contractId: string
  readonly contractNumber: string
  readonly status: string
  readonly cityName: string
  readonly page: number
  readonly snippet: string
}

const ENTRIES: readonly MockEntry[] = [
  {
    contractId: '00000000-0000-4000-8000-000000000101',
    contractNumber: 'SYN-2001',
    status: 'active',
    cityName: 'الرياض',
    page: 3,
    snippet: 'نص تجريبي: يتجدد العقد تلقائيًا لمدة مماثلة ما لم يُخطر أحد الطرفين الآخر.',
  },
  {
    contractId: '00000000-0000-4000-8000-000000000102',
    contractNumber: 'SYN-2002',
    status: 'active',
    cityName: 'جدة',
    page: 5,
    snippet: 'نص تجريبي: تزيد الأجرة السنوية بنسبة ثابتة عند كل تجديد للعقد.',
  },
  {
    contractId: '00000000-0000-4000-8000-000000000103',
    contractNumber: 'SYN-2003',
    status: 'expired',
    cityName: 'الدمام',
    page: 1,
    snippet: 'نص تجريبي يحوي <script>alert(1)</script> ليظهر كنص عادي في العقد.',
  },
]

function highlightsFor(snippet: string, terms: readonly string[]): Highlight[] {
  const ranges: Highlight[] = []
  for (const term of terms) {
    let from = 0
    for (;;) {
      const start = snippet.indexOf(term, from)
      if (start < 0) {
        break
      }
      ranges.push({ start, end: start + term.length })
      from = start + term.length
    }
  }
  return ranges.sort((a, b) => a.start - b.start)
}

export class MockSearchClient implements SearchClient {
  readonly mock = true
  private requests = 0

  async search(body: SearchRequest, signal?: AbortSignal): Promise<SearchOutcome> {
    this.requests += 1
    await new Promise((resolve) => setTimeout(resolve, 0))
    if (signal?.aborted === true) {
      return { kind: 'error' }
    }
    const terms = body.query.split(/\s+/).filter((term) => term.length > 1)
    const limit = Math.min(Math.max(body.limit ?? 10, 1), 20)
    const status = body.status ?? 'active'
    const readable = ENTRIES.filter((entry) => status === 'any' || entry.status === status)
    const results: SearchResult[] = readable.map((entry) => ({
      ...entry,
      highlights: highlightsFor(entry.snippet, terms),
      newerVersionPending: false,
    }))
      .filter((entry) => entry.highlights.length > 0)
      .slice(0, limit)
    return {
      kind: 'ok',
      data: { results, requestId: `mock-${String(this.requests)}` },
    }
  }
}
