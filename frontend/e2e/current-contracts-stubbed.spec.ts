// The views of the contracts and the derived status (docs/design/bulk-import-design.md, 5.0, 5.1
// and 6.2), every API answer given by the test: axe, the keyboard, right-to-left order and a
// narrow screen. Needs only the Vite dev server. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const CONVERSATION = '00000000-0000-4000-8000-00000000c001'
const WHEN = '2026-12-28T09:00:00Z'
const idOf = (n: number) => `aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa${String(n)}`

interface Row extends Record<string, unknown> {
  readonly status: string
  readonly contract_number: string
  readonly effective_to: string | null
}

const contract = (n: number, status: string, change: Record<string, unknown> = {}): Row => ({
  id: idOf(n),
  contract_number: `SYN-600${String(n)}`,
  showroom_name: null,
  city: RIYADH,
  status,
  renewed_by: null,
  renewal_confirmed: false,
  effective_from: '2025-01-01',
  effective_to: '2027-12-31',
  unconfirmed: [],
  archived: false,
  // The administrators' table reads these; the readers' list ignores them.
  start_hijri: null,
  end_hijri: null,
  annual_rent: 48000,
  end_not_stated: false,
  rent_not_stated: false,
  lessee_name: null,
  unit_number: null,
  confirmation: 'confirmed',
  number_confirmed_at: null,
  terms_confirmed_at: null,
  number_confirmed_by: null,
  terms_confirmed_by: null,
  version: 1,
  version_count: 1,
  newer_version_pending: false,
  page_count: 3,
  created_at: '2026-11-20T10:00:00Z',
  ...change,
})

const CONTRACTS = [
  contract(1, 'active'),
  contract(2, 'active', { effective_to: null }),
  contract(3, 'not_started', { effective_from: '2028-01-01', effective_to: '2029-12-31' }),
  contract(4, 'expired', {
    effective_to: '2026-06-30',
    renewed_by: { contract_id: idOf(3), contract_number: 'SYN-6003', starts_on: '2028-01-01' },
    renewal_confirmed: true,
  }),
  contract(5, 'renewed', { effective_to: '2025-12-31', renewal_confirmed: true }),
  contract(6, 'expired', { effective_to: '2026-03-31', renewal_confirmed: true, archived: true }),
]
const VIEWS: Readonly<Record<string, readonly string[]>> = {
  current: ['active'],
  upcoming: ['not_started'],
  archive: ['expired', 'renewed'],
}

const source = (n: number, status: string, page: number | null) => ({
  contract_id: idOf(n),
  contract_number: `SYN-600${String(n)}`,
  city_name: 'الرياض',
  page,
  status,
})

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** Returns the bodies of the searches sent. */
async function stubApi(page: Page, contracts = CONTRACTS): Promise<unknown[]> {
  const searches: unknown[] = []
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      switch (url.pathname) {
        case '/api/health/live':
          return route.fulfill({ json: { status: 'ok' } })
        case '/api/me':
          return route.fulfill({
            json: {
              display_name: 'قارئ تجريبي',
              cities: [RIYADH],
              permissions: ['contract:read', 'contract:read_details'],
            },
          })
        case '/api/contracts':
        case '/api/admin/contracts': {
          const view = VIEWS[url.searchParams.get('view') ?? ''] ?? []
          const status = url.searchParams.get('status')
          const items = contracts.filter(
            (item) =>
              view.includes(item.status) &&
              (url.searchParams.get('end_unknown') === null || item.effective_to === null) &&
              (status === null || item.status === status) &&
              item.contract_number.includes(url.searchParams.get('q') ?? ''),
          )
          return route.fulfill({ json: { items, next_cursor: null, total: items.length } })
        }
        case '/api/search': {
          const body = request.postDataJSON() as { status: string }
          searches.push(body)
          const results = [source(1, 'active', 3), source(4, 'expired', 2)]
            .filter((item) => body.status === 'any' || item.status === body.status)
            .map((item) => ({ ...item, snippet: 'نص تجريبي', highlights: [] }))
          return route.fulfill({ json: { results, request_id: 'e2e' } })
        }
        case '/api/chat':
          return route.fulfill({
            contentType: 'text/event-stream',
            body:
              sse('delta', { text: 'جواب [1][2]' }) +
              sse('citations', [
                { ...source(1, 'active', 3), snippet: 'نص تجريبي' },
                { ...source(5, 'renewed', null), snippet: '' },
              ]) +
              sse('done', { request_id: 'e2e', saved: true, conversation_id: CONVERSATION }),
          })
        case '/api/chat/conversations':
          return route.fulfill({ json: { items: [], next_cursor: null, total: 0, max_conversations: 200 } })
        case `/api/chat/conversations/${CONVERSATION}`:
          return route.fulfill({
            json: {
              id: CONVERSATION,
              title: 'سؤال',
              message_count: 2,
              max_messages: 100,
              messages: [
                { position: 1, role: 'user', content: 'سؤال', created_at: WHEN },
                {
                  position: 2,
                  role: 'assistant',
                  hidden: false,
                  content: 'جواب محفوظ [1][2]',
                  created_at: WHEN,
                  results: [],
                  citations: [source(4, 'expired', 2), source(3, 'not_started', null)],
                },
              ],
            },
          })
        default:
          return route.fulfill({ status: 404, json: {} })
      }
    },
  )
  return searches
}

async function axe(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

/** The page never scrolls sideways: a wide table scrolls inside its own box. */
async function expectNoSidewaysScroll(page: Page): Promise<void> {
  const extra = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
  expect(extra).toBeLessThanOrEqual(0)
}

test('the readers’ list: three views by keyboard, right to left; axe (stubbed API)', async ({ page }) => {
  await stubApi(page)
  await page.goto('/contracts')
  const rows = page.locator('table tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(rows.nth(1)).toContainText('تاريخ النهاية غير معروف')
  const current = page.getByRole('tab', { name: 'العقود السارية' })
  const upcoming = page.getByRole('tab', { name: 'العقود القادمة' })
  const archive = page.getByRole('tab', { name: 'الأرشيف' })
  await expect(current).toHaveAttribute('aria-selected', 'true')
  await expect(upcoming).toBeVisible()
  expect(await axe(page), 'current').toEqual([])

  // The first tab is the rightmost one, and the left arrow goes on from it.
  const [first, last] = [await current.boundingBox(), await archive.boundingBox()]
  expect(first?.x ?? 0).toBeGreaterThan(last?.x ?? Infinity)
  // The filter for an unknown end date, by keyboard, applied at once.
  await page.getByRole('button', { name: 'بحث في القائمة' }).focus()
  await page.keyboard.press('Tab')
  const filter = page.getByRole('checkbox', { name: 'تاريخ النهاية غير معروف فقط' })
  await expect(filter).toBeFocused()
  await page.keyboard.press('Space')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText('SYN-6002')
  expect(await axe(page), 'end date unknown').toEqual([])
  await page.keyboard.press('Space')
  await expect(rows).toHaveCount(2)
  await page.keyboard.press('Tab')
  await expect(current).toBeFocused()
  await page.keyboard.press('ArrowLeft')
  await expect(upcoming).toBeFocused()
  await expect(current).toHaveAttribute('aria-selected', 'true')
  await page.keyboard.press('Enter')
  await expect(page.getByText('يبدأ في ١ يناير ٢٠٢٨')).toBeVisible()
  expect(await axe(page), 'upcoming').toEqual([])

  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('Space')
  await expect(rows).toHaveCount(3)
  await expect(rows.first()).toContainText('يبدأ التجديد في ١ يناير ٢٠٢٨')
  // A renewal this user cannot read: only that it is confirmed.
  await expect(rows.nth(2)).toContainText('يوجد تجديد مؤكد')
  await expect(rows.first().getByRole('link', { name: 'SYN-6003' })).toBeVisible()
  expect(await axe(page), 'archive').toEqual([])

  // A number that the open view does not have: the other view is named and opened.
  const search = page.getByRole('search').getByRole('searchbox')
  await search.fill('SYN-6001')
  await search.press('Enter')
  const go = page.getByRole('button', { name: 'عرضها في «العقود السارية»' })
  await expect(go).toBeVisible()
  expect(await axe(page), 'found in another view').toEqual([])
  await go.focus()
  await page.keyboard.press('Enter')
  await expect(rows).toHaveCount(1)
  await expect(current).toBeFocused()
  expect(new URL(page.url()).search).toBe('')
})

test('without an upcoming contract there is no upcoming tab (stubbed API)', async ({ page }) => {
  await stubApi(page, CONTRACTS.filter((item) => item.status !== 'not_started'))
  const asked = page.waitForResponse((r) => new URL(r.url()).searchParams.get('view') === 'upcoming')
  await page.goto('/contracts')
  await (await asked).finished()
  await expect(page.locator('table tbody tr')).toHaveCount(2)
  await expect(page.getByRole('tab')).toHaveText(['العقود السارية', 'الأرشيف'])
})

test('the administrators’ table: the same views, the status filter and a hidden contract; axe (stubbed API)', async ({
  page,
}) => {
  await stubApi(page)
  await page.goto('/admin/contracts')
  const rows = page.locator('table tbody tr')
  await expect(rows).toHaveCount(2)
  await expect(page.getByRole('tab')).toHaveText(['العقود السارية', 'العقود القادمة', 'الأرشيف'])
  // No list of cities for this user: the status is the first select of the form.
  await page.getByRole('form', { name: 'ترشيح العقود وترتيبها' }).getByRole('combobox').first().selectOption('expired')
  await page.getByRole('button', { name: 'تطبيق' }).click()
  await expect(rows).toHaveCount(2)
  await expect(page.getByRole('tab', { name: 'الأرشيف' })).toHaveAttribute('aria-selected', 'true')
  await expect(page.getByText('عقد مخفي')).toHaveCount(1)
  expect(await axe(page), 'archive').toEqual([])
})

test('the search opens on current contracts and shows each status; axe (stubbed API)', async ({ page }) => {
  const searches = await stubApi(page)
  await page.goto('/search')
  const input = page.getByLabel('عبارة البحث')
  await input.fill('صيانة')
  await input.press('Enter')
  const results = page.getByRole('list', { name: 'نتائج البحث' }).getByRole('listitem')
  await expect(results).toHaveCount(1)
  await expect(results.first()).toContainText('ساري')

  await page.keyboard.press('Tab')
  const filter = page.getByLabel('حالة العقد')
  await expect(filter).toBeFocused()
  await filter.selectOption({ label: 'كل الحالات' })
  await input.press('Enter')
  await expect(results).toHaveCount(2)
  await expect(results.nth(1)).toContainText('منتهي')
  expect(searches).toEqual([
    { query: 'صيانة', limit: 10, status: 'active' },
    { query: 'صيانة', limit: 10, status: 'any' },
  ])
  expect(await axe(page)).toEqual([])
})

test('chat sources carry the status, in a new answer and in a saved one; axe (stubbed API)', async ({ page }) => {
  await stubApi(page)
  await page.goto('/chat')
  await page.getByLabel('سؤالك').fill('سؤال')
  await page.getByRole('button', { name: 'إرسال' }).click()
  const sources = page.getByRole('list', { name: 'مراجع الإجابة' })
  const chip = sources.getByRole('button', { name: 'عرض العقد SYN-6001، ساري، صفحة ٣' })
  await expect(chip.getByText('ساري')).toBeVisible()
  await expect(sources.getByRole('link', { name: /SYN-6005/ })).toContainText('منتهي — تم تجديده')
  await chip.click()
  await expect(page.getByRole('region', { name: 'صفحة العقد' }).getByText('ساري')).toBeVisible()
  expect(await axe(page), 'a new answer').toEqual([])

  await page.goto(`/chat/${CONVERSATION}`)
  await expect(sources.getByRole('button', { name: /SYN-6004/ })).toContainText('منتهي')
  await expect(sources.getByRole('link', { name: /SYN-6003/ })).toContainText('لم يبدأ بعد')
  await expect(page.getByText(/حالة العقد بجانب المرجع هي حالته عند فتح المحادثة/)).toBeVisible()
  expect(await axe(page), 'a saved answer').toEqual([])
})

test('a narrow screen: the tabs, the search filter and the sources fit (stubbed API)', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 })
  await stubApi(page)
  for (const path of ['/search', `/chat/${CONVERSATION}`]) {
    await page.goto(path)
    await expect(page.getByRole('heading').nth(1)).toBeVisible()
    await expectNoSidewaysScroll(page)
  }
  await page.goto('/contracts')
  const tabs = page.getByRole('tab')
  await expect(tabs).toHaveCount(3)
  for (const tab of await tabs.all()) {
    const box = await tab.boundingBox()
    expect(box?.x ?? -1).toBeGreaterThanOrEqual(0)
    expect((box?.x ?? 0) + (box?.width ?? Infinity)).toBeLessThanOrEqual(360)
  }
})
