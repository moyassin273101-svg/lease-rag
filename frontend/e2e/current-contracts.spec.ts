// The views of the contracts and the status in the search, against the real API
// (docs/design/bulk-import-design.md, 5.0, 5.1, 6.2 and 8.2). Reads only. What a view must show is
// asked from the API, not written here, because other specs change seeded contracts. The seed has
// no upcoming contract and none with an unknown end date that this user reads; those are covered in
// current-contracts-stubbed.spec.ts.
import type { Page } from '@playwright/test'
import { expect, signIn, test, userFrom } from './support'

interface Item {
  readonly contract_number: string
  readonly status: string
  readonly renewal_confirmed: boolean
}

async function listed(page: Page, query: string): Promise<Item[]> {
  const response = await page.request.get(`/api/contracts?limit=50${query}`)
  expect(response.status()).toBe(200)
  const body = (await response.json()) as { items: Item[]; next_cursor: string | null }
  expect(body.next_cursor, 'one page holds the synthetic seed').toBeNull()
  return body.items
}

const numbers = (items: readonly Item[]): string[] => items.map((item) => item.contract_number).sort()

test('34. current contracts first, the archive on its own tab, and the search in both (real API)', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  const [all, current, upcoming, archive] = await Promise.all([
    listed(page, ''),
    listed(page, '&view=current'),
    listed(page, '&view=upcoming'),
    listed(page, '&view=archive'),
  ])
  // Every contract the user reads is in exactly one view.
  expect(numbers([...current, ...upcoming, ...archive])).toEqual(numbers(all))
  expect(new Set(current.map((item) => item.status))).toEqual(new Set(['active']))
  expect(archive.length).toBeGreaterThan(0)
  expect(archive.every((item) => ['expired', 'renewed'].includes(item.status))).toBe(true)

  await page.goto('/contracts')
  // The first link of a row is the contract; a second one is its renewal.
  const shown = async (): Promise<string[]> =>
    (await page.locator('table tbody tr').evaluateAll((rows) =>
      rows.map((row) => row.querySelector('a')?.textContent.trim() ?? ''),
    )).sort()
  await expect(page.getByRole('tab', { name: 'العقود السارية' })).toHaveAttribute('aria-selected', 'true')
  await expect.poll(shown).toEqual(numbers(current))
  await page.getByRole('tab', { name: 'الأرشيف' }).click()
  await expect.poll(shown).toEqual(numbers(archive))

  // The filter reaches the API with the open view.
  const filtered = page.waitForResponse((response) => {
    const url = new URL(response.url())
    return url.pathname === '/api/contracts' && url.searchParams.get('end_unknown') === 'true'
  })
  await page.getByRole('checkbox', { name: 'تاريخ النهاية غير معروف فقط' }).check()
  const answer = await filtered
  expect(answer.status()).toBe(200)
  expect(new URL(answer.url()).searchParams.get('view')).toBe('archive')

  // An unknown view is refused, not ignored.
  expect((await page.request.get('/api/contracts?view=other')).status()).toBe(422)

  // The search asks for current contracts until the user chooses otherwise.
  await page.goto('/search')
  const input = page.getByLabel('عبارة البحث')
  const results = page.getByRole('list', { name: 'نتائج البحث' }).getByRole('listitem')
  for (const [label, status] of [[null, 'active'], ['كل الحالات', 'any']] as const) {
    if (label !== null) {
      await page.getByLabel('حالة العقد').selectOption({ label })
    }
    const searched = page.waitForResponse((response) => new URL(response.url()).pathname === '/api/search')
    await input.fill('الإيجار')
    await input.press('Enter')
    const response = await searched
    expect(response.status()).toBe(200)
    expect((response.request().postDataJSON() as { status: string }).status).toBe(status)
    const found = ((await response.json()) as { results: { status: string }[] }).results
    expect(found.length).toBeGreaterThan(0)
    if (status === 'active') {
      expect(found.every((item) => item.status === 'active')).toBe(true)
    }
    await expect(results).toHaveCount(found.length)
  }
})
