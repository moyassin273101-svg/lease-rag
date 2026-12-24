// Unconfirmed dates (F-139): the list and the contract page mark a date the API reports as
// extracted and not confirmed. The seed has no extracted dates, so the test takes the real API
// answer and changes only its `unconfirmed` field; everything else is what the server sent.
// Synthetic data only.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'
import { expect, signIn, test, userFrom } from './support'

const MARK = 'مستخرج آليًا — غير مؤكد'
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

type Body = Record<string, unknown>

/** Marks `effective_to` as unconfirmed in every contract the API returns (list and detail). */
async function markEndUnconfirmed(page: Page): Promise<void> {
  await page.route(/\/api\/contracts(\/[0-9a-f-]{36})?(\?.*)?$/, async (route) => {
    const response = await route.fetch()
    const body = (await response.json()) as Body
    const mark = (item: Body): Body =>
      item['effective_to'] === null ? item : { ...item, unconfirmed: ['effective_to'] }
    const changed = Array.isArray(body['items'])
      ? { ...body, items: (body['items'] as Body[]).map(mark) }
      : mark(body)
    await route.fulfill({ response, json: changed })
  })
}

test('the list and the contract page mark an unconfirmed end date; axe passes', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await markEndUnconfirmed(page)
  await page.goto('/')

  const table = page.getByRole('table')
  const first = table.getByRole('row').nth(1)
  await expect(first).toContainText(MARK)
  // Only the end date is marked: the mark appears once per row, after the en dash.
  await expect(first.getByText(MARK)).toHaveCount(1)
  expect(await first.innerText()).toMatch(new RegExp(`–[^–]*${MARK}`))
  const listAxe = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  expect(listAxe.violations.map((violation) => violation.id)).toEqual([])

  await first.getByRole('link').first().click()
  const end = page.locator('dt', { hasText: 'نهاية السريان' }).locator('xpath=following-sibling::dd[1]')
  await expect(end).toContainText(MARK)
  const start = page.locator('dt', { hasText: 'بداية السريان' }).locator('xpath=following-sibling::dd[1]')
  await expect(start).not.toContainText(MARK)
  const detailAxe = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  expect(detailAxe.violations.map((violation) => violation.id)).toEqual([])
})

test('without the flag nothing is marked', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await page.goto('/')
  await expect(page.getByRole('table').getByRole('row').nth(1)).toBeVisible()
  await expect(page.getByText(MARK)).toHaveCount(0)
})
