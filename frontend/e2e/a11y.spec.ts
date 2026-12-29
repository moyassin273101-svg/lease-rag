// P-20F: axe (WCAG 2.1 A and AA rules) on every screen. Serious and critical violations fail the
// test; every violation is printed, so the report can list them per screen. Synthetic data only.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { expect, signIn, test, userFrom } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

async function scan(page: Page, screen: string): Promise<void> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  for (const violation of result.violations) {
    console.log(
      `[axe] ${screen}: ${violation.id} (${violation.impact ?? 'n/a'}) x${String(violation.nodes.length)}`,
    )
  }
  if (result.violations.length === 0) {
    console.log(`[axe] ${screen}: none`)
  }
  const blocking = result.violations
    .filter((violation) => violation.impact === 'serious' || violation.impact === 'critical')
    .map((violation) => `${violation.id}: ${violation.nodes.map((node) => node.target.join(' ')).join(', ')}`)
  expect(blocking, `serious or critical axe violations on ${screen}`).toEqual([])
}

test('a11y: login screen', async ({ page }) => {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'تسجيل الدخول' })).toBeVisible()
  await expect(page.getByLabel('اسم المستخدم')).toBeVisible()
  await expect(page.getByLabel('كلمة المرور')).toHaveAttribute('type', 'password')
  // The logo file is not in the repository: on this stack the text fallback stands in its place.
  await expect(page.getByRole('img', { name: 'درعة · DERAAH' }).first()).toBeVisible()
  // The development picker offers the synthetic users, but never the no-city user.
  await expect(page.getByRole('button', { name: /\(dev\)/ }).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'No-city user (dev)' })).toHaveCount(0)
  // Contrast is part of the WCAG 2 AA tags scanned here (color-contrast).
  await scan(page, 'login')
})

test('a11y: contracts, detail, search, chat (user A)', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))

  await page.goto('/contracts')
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  await scan(page, 'contracts list')

  await page.locator('table tbody tr a').first().click()
  await expect(page.getByText('بداية السريان')).toBeVisible()
  await scan(page, 'contract detail')

  await page.goto('/search')
  const input = page.getByLabel('عبارة البحث')
  await input.fill('صيانة المصاعد')
  await input.press('Enter')
  // The results themselves, not only the status line (it exists while the request runs).
  await expect(page.getByRole('list', { name: 'نتائج البحث' }).getByRole('listitem').first()).toBeVisible()
  await scan(page, 'search (results)')

  await page.goto('/chat')
  await expect(page.getByRole('heading').first()).toBeVisible()
  await scan(page, 'chat shell')
})

test('a11y: admin tabs and contract detail with versions (admin)', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  const tabs = [
    ['/admin/pending', 'العقود بانتظار تأكيد المدينة'],
    ['/admin/uploads', 'الملفات المرفوعة'],
    ['/admin/attention', 'نسخ بحاجة إلى متابعة'],
    ['/admin/cities', 'المدن'],
    ['/admin/users', 'المستخدمون'],
  ] as const
  for (const [path, heading] of tabs) {
    await page.goto(path)
    const region = page.getByRole('region', { name: heading, exact: true })
    await expect(region).toBeVisible()
    await expect(region).not.toHaveAttribute('aria-busy', 'true')
    await scan(page, `admin ${path}`)
  }

  // Open states: the confirmation step and an edit form (nothing is submitted).
  await page.goto('/admin/cities')
  const off = page.getByRole('button', { name: /^إيقاف مدينة / }).first()
  await off.click()
  await expect(page.getByRole('alertdialog')).toBeVisible()
  await scan(page, 'admin cities (confirmation step open)')
  await page.keyboard.press('Escape')
  await expect(off).toBeFocused()

  await page.goto('/admin/users')
  const edit = page.getByRole('button', { name: /^تعديل المدن للمستخدم / }).first()
  await edit.click()
  await expect(page.getByRole('group').first()).toBeVisible()
  await scan(page, 'admin users (city editor open)')

  await page.goto('/contracts')
  await page.locator('table tbody tr a').first().click()
  // The version items, not only the heading (it is shown while loading and on an error too).
  await expect(page.getByRole('list', { name: 'نسخ المستند' }).getByRole('listitem').first()).toBeVisible()
  await scan(page, 'contract detail (admin, versions)')
})
