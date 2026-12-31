// P-23F: how the chat screen renders the agentic `results` event (#41), against a stack started
// with LEASE_LLM_PROVIDER=fake_tools. The fake model calls a fixed tool for three known
// questions (src/lease_rag/providers/fake.py, E2E_TOOL_QUESTIONS); the tools run for real, under
// RLS, on the synthetic seed. #41's agentic.spec.ts checks the events; this spec checks the
// screen: table, count, aggregate. Skipped unless E2E_CHAT_MODEL=fake_tools.
import AxeBuilder from '@axe-core/playwright'

import { expect, signIn, test, userFrom } from './support'

// city_a reads SYN-0001..SYN-0005 (any status) and any SYN-E2E- contract another spec created in
// its city (as in agentic.spec.ts); no other city's contract may appear.
const CITY_A = ['SYN-0001', 'SYN-0002', 'SYN-0003', 'SYN-0004', 'SYN-0005']
const ANSWER = 'النتائج معروضة في الجدول [1].'

test.describe('P-23F: agentic results on the chat screen', () => {
  test.skip(process.env['E2E_CHAT_MODEL'] !== 'fake_tools', 'set E2E_CHAT_MODEL=fake_tools')

  test.beforeEach(async ({ page }) => {
    await signIn(page, userFrom('E2E_USER_A'))
    await page.goto('/chat')
  })

  async function ask(page: import('@playwright/test').Page, question: string) {
    const input = page.getByLabel('سؤالك')
    await expect(input).toBeEnabled()
    await input.fill(question)
    await page.getByRole('button', { name: 'إرسال' }).click()
    await expect(page.getByText(ANSWER)).toBeVisible()
  }

  // F-135: the fake asks every tool with {"status": "any"}; the server's applied filters are the
  // only chip. Read-only list items, never controls.
  async function expectChips(page: import('@playwright/test').Page) {
    const chips = page.getByRole('list', { name: 'المرشحات المطبقة' })
    await expect(chips.getByRole('listitem')).toHaveText(['الحالة: الكل'])
    await expect(chips.locator('button, a, input')).toHaveCount(0)
  }

  test('list: a table of the caller’s contracts with links, badges and a caption', async ({
    page,
  }) => {
    await ask(page, 'اعرض كل عقودي')
    await expectChips(page)
    const table = page.getByRole('table')
    await expect(table.locator('caption')).toContainText('العقود المطابقة: ')
    await expect(table.getByRole('columnheader')).toHaveCount(6)
    const numbers = (await table.getByRole('rowheader').getByRole('link').allInnerTexts()).map(
      (text) => text.trim(),
    )
    expect(numbers.filter((n) => !n.startsWith('SYN-E2E-')).sort()).toEqual(CITY_A)
    await expect(table.locator('.badge').first()).toBeVisible()
    await expect(page.locator('.visually-hidden[role="status"]')).toContainText(/[٠-٩]/)

    // axe on the answer with chips and table (every violation fails; a11y.spec.ts has no results).
    const axe = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
    expect(axe.violations.map((violation) => violation.id)).toEqual([])

    // P-24: saved with its results. After a reload the table comes from the archive, unchanged.
    await expect(page).toHaveURL(/\/chat\/[0-9a-f-]{36}$/)
    const rows = await table.locator('tbody tr').allInnerTexts()
    await page.reload()
    await expect(page.getByText(ANSWER)).toBeVisible()
    await expect(page.getByText(/^القيم كما كانت في تاريخ الرد: /)).toBeVisible()
    await expectChips(page)
    expect(await table.locator('tbody tr').allInnerTexts()).toEqual(rows)

    await table.getByRole('link', { name: 'SYN-0001' }).click()
    await expect(page).toHaveURL(/\/contracts\/[0-9a-f-]{36}$/)
  })

  test('count: one highlighted number', async ({ page }) => {
    await ask(page, 'كم عدد عقودي؟')
    await expectChips(page)
    // At least city_a's five seed contracts (more when another spec added one).
    const value = await page.locator('.chat-result__value').innerText()
    expect(value).toMatch(/^[٠-٩]+$/)
    const western = value.replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660))
    expect(Number(western)).toBeGreaterThanOrEqual(5)
    await expect(page.getByText('عدد العقود المطابقة', { exact: true })).toBeVisible()
  })

  test('aggregate: the value (none in the seed) and its label; nothing about ungrounded numbers', async ({
    page,
  }) => {
    await ask(page, 'ما متوسط الإيجار السنوي لعقودي؟')
    await expectChips(page)
    // The seed has no extracted rents: the value is null over zero contracts with a rent.
    await expect(page.locator('.chat-result__value')).toHaveText('—')
    await expect(page.locator('.chat-result__label')).toHaveText(
      'متوسط الإيجار السنوي — من ٠ عقود لها قيمة إيجار',
    )
    await expect(page.getByRole('alert')).toHaveCount(0)
  })
})
