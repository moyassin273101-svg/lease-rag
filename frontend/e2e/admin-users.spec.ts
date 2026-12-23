// Admin users screen: deactivate and reactivate, and a temporary password shown once. Changes a
// seeded user (the read-all reader, used by no other spec) and puts it back; run it on a
// disposable stack. Synthetic data only; the temporary password exists only in that stack.
import AxeBuilder from '@axe-core/playwright'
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

    // The user's ID, to put it back through the API if a step below fails.
    const listed = (await (await page.request.get('/api/admin/users')).json()) as {
      items: { id: string; display_name: string }[]
    }
    const id = listed.items.find((item) => item.display_name === target)?.id
    expect(id).toBeDefined()
    try {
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
    } finally {
      // Always leave the seed user active (idempotent when the steps above did it already).
      const origin = new URL(page.url()).origin
      await page.request.patch(`/api/admin/users/${id ?? ''}`, {
        data: { is_active: true },
        headers: { Origin: origin },
      })
    }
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
    const issued = ((await response.json()) as { temporary_password: string }).temporary_password

    const dialog = page.getByRole('alertdialog', { name: `كلمة مرور مؤقتة لـ ${target}` })
    const secret = (await dialog.locator('code').innerText()).trim()
    // The dialog shows exactly the value the server issued, not just any long string.
    expect(secret).toBe(issued)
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

    // Signing in with it and the forced change are covered by e2e/password.spec.ts, on the stack
    // with the password login (the development login used here is off there).
  })
})
