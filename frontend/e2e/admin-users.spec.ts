// Admin users screen: deactivate and reactivate, and a temporary password shown once. Changes a
// seeded user (the read-all reader, used by no other spec) and puts it back; run it on a
// disposable stack. Synthetic data only; the temporary password exists only in that stack.
import AxeBuilder from '@axe-core/playwright'
import { request as apiRequest } from '@playwright/test'

import { displayNameOf, expect, me, signIn, test, userFrom } from './support'

const MANAGED = process.env['E2E_MANAGED'] ?? 'reader'
const LOGIN_NAME = 'e2e.managed'
const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

test.describe('admin users', () => {
  test.beforeEach(async ({ page }) => {
    await signIn(page, userFrom('E2E_ADMIN'))
    test.skip(!(await me(page)).permissions.includes('user:manage'), 'the admin user lacks user:manage')
  })

  test('deactivate says sessions end now; reactivate restores the user', async ({ page }) => {
    const target = await displayNameOf(page, MANAGED)
    await page.goto('/admin/users')
    const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
    await page.getByRole('searchbox', { name: 'بحث بالاسم أو الدور' }).fill(target)
    const row = table.locator('tr', { hasText: target })
    await expect(row).toHaveCount(1)

    await row.getByRole('button', { name: `إيقاف ${target}` }).click()
    await expect(row.getByRole('alertdialog')).toContainText('تنتهي كل جلساته الآن')
    const off = page.waitForResponse((r) => r.request().method() === 'PATCH')
    await row.getByRole('button', { name: 'تأكيد الإيقاف' }).click()
    expect((await off).status()).toBe(200)
    await expect(row.locator('td').nth(1)).toHaveText('غير نشط')

    const on = page.waitForResponse((r) => r.request().method() === 'PATCH')
    await row.getByRole('button', { name: `تفعيل ${target}` }).click()
    expect((await on).status()).toBe(200)
    await expect(row.locator('td').nth(1)).toHaveText('نشط')
  })

  test('a temporary password is shown once, passes axe, and is gone after closing', async ({ page }) => {
    const target = await displayNameOf(page, MANAGED)
    await page.goto('/admin/users')
    const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
    const row = table.locator('tr', { hasText: target })
    await row.getByRole('button', { name: `كلمة مرور مؤقتة للمستخدم ${target}` }).click()
    await row.getByLabel('اسم الدخول').fill(LOGIN_NAME)
    const answer = page.waitForResponse((r) => r.request().method() === 'POST' && r.url().endsWith('/password'))
    await row.getByRole('button', { name: 'إنشاء كلمة المرور' }).click()
    const response = await answer
    expect(response.status()).toBe(200)
    expect(response.headers()['cache-control']).toContain('no-store')

    const dialog = page.getByRole('alertdialog', { name: `كلمة مرور مؤقتة لـ ${target}` })
    const secret = (await dialog.locator('code').innerText()).trim()
    expect(secret.length).toBeGreaterThanOrEqual(8)
    await expect(dialog).toContainText(LOGIN_NAME)
    await expect(dialog.getByRole('button', { name: 'نسخ كلمة المرور' })).toBeVisible()
    await expect(dialog.getByRole('button', { name: 'تم التسليم، إغلاق' })).toBeFocused()
    expect(page.url()).not.toContain(secret)

    const axe = await new AxeBuilder({ page }).withTags(TAGS).analyze()
    expect(axe.violations.map((violation) => violation.id)).toEqual([])

    await dialog.getByRole('button', { name: 'تم التسليم، إغلاق' }).click()
    await expect(page.getByRole('status').filter({ hasText: `أُنشئت كلمة مرور مؤقتة لـ ${target}` })).toBeVisible()
    await expect(page.locator('body')).not.toContainText(secret)
    const stored = await page.evaluate(() =>
      [localStorage, sessionStorage]
        .flatMap((storage) => Array.from({ length: storage.length }, (_, i) => storage.getItem(storage.key(i) ?? '')))
        .join('|'),
    )
    expect(stored).not.toContain(secret)

    // With the password login on, the password works and must be changed first (P-18 flow).
    const fresh = await apiRequest.newContext({ baseURL: new URL(page.url()).origin })
    const login = await fresh.post('/api/auth/login', {
      data: { username: LOGIN_NAME, password: secret },
      headers: { Origin: new URL(page.url()).origin },
    })
    if (login.status() !== 404) {
      expect(login.status()).toBe(200)
      expect(((await login.json()) as { must_change_password: boolean }).must_change_password).toBe(true)
    }
    await fresh.dispose()
  })
})
