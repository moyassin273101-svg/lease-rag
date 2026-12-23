// P-18: the interim username and password login against a stack started with
// LEASE_PASSWORD_LOGIN=true (the development login is then not offered). Synthetic data only.
//
// Needs a user with a temporary password, made by the bootstrap tool or the admin API:
//   E2E_PASSWORD_USER   the login name
//   E2E_PASSWORD_TEMP   its temporary password (shown once when it was set)
// Without them the spec is skipped (the CI e2e stack runs the development login).
import { expect, test } from './support'

const USER = process.env['E2E_PASSWORD_USER']
const TEMPORARY = process.env['E2E_PASSWORD_TEMP']
const NAV = 'التنقل الرئيسي'

test('P-18: password login, forced change at the first login, then the normal screens', async ({
  page,
  request,
}) => {
  test.skip(!USER || !TEMPORARY, 'set E2E_PASSWORD_USER and E2E_PASSWORD_TEMP')
  const user = USER ?? ''
  const replacement = `e2e-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

  // The temporary password the admin endpoint made (the one the admin users screen shows once)
  // signs in, and the answer demands a change. Own request context: the page's session is apart.
  // The trusted origin the CI step uses for its admin calls (the API's CSRF check).
  const origin = 'http://127.0.0.1:5173'
  const login = await request.post('/api/auth/login', {
    data: { username: user, password: TEMPORARY },
    headers: { Origin: origin },
  })
  expect(login.status()).toBe(200)
  expect(await login.json()).toEqual({ must_change_password: true })

  await page.goto('/login')
  // No development user list on this stack.
  await expect(page.getByLabel('اسم المستخدم', { exact: true })).toBeVisible()

  // One wrong password: the generic message, nothing about the name.
  await page.getByLabel('اسم المستخدم', { exact: true }).fill(user)
  await page.getByLabel('كلمة المرور', { exact: true }).fill('definitely-not-the-password')
  await page.getByRole('button', { name: 'دخول' }).click()
  await expect(page.getByRole('alert')).toHaveText('اسم المستخدم أو كلمة المرور غير صحيحة.')

  await page.getByLabel('اسم المستخدم', { exact: true }).fill(user)
  await page.getByLabel('كلمة المرور', { exact: true }).fill(TEMPORARY ?? '')
  await page.getByRole('button', { name: 'دخول' }).click()

  // A temporary password: only the change screen, no navigation.
  await expect(page.getByText('كلمة المرور الحالية مؤقتة: غيّرها للمتابعة.')).toBeVisible()
  await expect(page.getByRole('navigation', { name: NAV })).toHaveCount(0)
  expect((await page.request.get('/api/contracts')).status()).toBe(403)

  await page.getByLabel('كلمة المرور الحالية', { exact: true }).fill(TEMPORARY ?? '')
  await page.getByLabel('كلمة المرور الجديدة', { exact: true }).fill(replacement)
  await page.getByLabel('تأكيد كلمة المرور الجديدة').fill(replacement)
  await page.getByRole('button', { name: 'حفظ' }).click()

  // The normal application, with the session the change issued.
  const nav = page.getByRole('navigation', { name: NAV })
  await expect(nav).toBeVisible()
  await nav.getByRole('link', { name: 'العقود' }).click()
  await expect(page.locator('table tbody tr').first()).toBeVisible()

  // The temporary password no longer works; the new one does.
  await page.getByRole('button', { name: 'تسجيل الخروج' }).click()
  await page.goto('/login')
  await page.getByLabel('اسم المستخدم', { exact: true }).fill(user)
  await page.getByLabel('كلمة المرور', { exact: true }).fill(TEMPORARY ?? '')
  await page.getByRole('button', { name: 'دخول' }).click()
  await expect(page.getByRole('alert')).toHaveText('اسم المستخدم أو كلمة المرور غير صحيحة.')
  await page.getByLabel('كلمة المرور', { exact: true }).fill(replacement)
  await page.getByRole('button', { name: 'دخول' }).click()
  await expect(page.getByRole('navigation', { name: NAV })).toBeVisible()
})
