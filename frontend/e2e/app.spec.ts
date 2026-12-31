// P-16F end-to-end scenarios against the development stack. Synthetic data only.
import type { Page } from '@playwright/test'
import { createWaitingContract, dbSetupAllowed, deleteContract } from './dbSetup'
import {
  ARABIC_DIGIT,
  displayNameOf,
  expect, guardContext,
  me,
  NOT_FOUND_TEXT,
  signIn,
  test,
  userFrom,
} from './support'

const NAV = 'التنقل الرئيسي'

test('1. shell is RTL Arabic and nothing is requested outside localhost', async ({ page }) => {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'تسجيل الدخول' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('dir', 'rtl')
  await expect(page.locator('html')).toHaveAttribute('lang', 'ar')
  // The external-request guard (support.ts) fails the test if anything left localhost.
})

test('2. user A sees only contracts in their own cities', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  const cities = new Set((await me(page)).cities.map((city) => city.name_ar))
  expect(cities.size).toBeGreaterThan(0)

  await page.goto('/contracts')
  const rows = page.locator('table tbody tr')
  await expect(rows.first()).toBeVisible()
  const shown = await rows.locator('td:nth-child(2)').allInnerTexts()
  expect(shown.length).toBeGreaterThan(0)
  for (const city of shown) {
    expect(cities.has(city.trim()), `city "${city}" is one of A's cities`).toBe(true)
  }
})

test('3. contract detail opens from the list with Arabic-Indic digits', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await page.goto('/contracts')
  const link = page.locator('table tbody tr a').first()
  const number = (await link.innerText()).trim()

  const response = page.waitForResponse((r) => /\/api\/contracts\/[0-9a-f-]{36}$/.test(r.url()))
  await link.click()
  expect((await response).status()).toBe(200)

  await expect(page.getByRole('heading', { name: new RegExp(number) })).toBeVisible()
  const fields = page.locator('dl.fields')
  await expect(fields.getByText('عدد الصفحات')).toBeVisible()
  await expect(fields.getByText('المدينة')).toBeVisible()
  expect(await fields.innerText()).toMatch(ARABIC_DIGIT)
  expect(await fields.innerText()).not.toMatch(/\d{4}-\d{2}-\d{2}/)
})

test('4. IDOR: another city, unknown, and malformed IDs give one identical view', async ({
  page,
  browser,
  externalRequests,
}) => {
  const userA = userFrom('E2E_USER_A')
  const userB = userFrom('E2E_USER_B')

  // Read a contract ID visible to B, in B's own browser context.
  const contextB = await browser.newContext()
  await guardContext(contextB, externalRequests)
  const pageB = await contextB.newPage()
  await signIn(pageB, userB)
  const listB = await pageB.request.get('/api/contracts?limit=1')
  expect(listB.status()).toBe(200)
  const idOfB = ((await listB.json()) as { items: { id: string }[] }).items[0]?.id
  expect(idOfB).toBeDefined()
  await contextB.close()

  await signIn(page, userA)
  const unknown = crypto.randomUUID()
  const views: string[] = []

  for (const id of [idOfB ?? '', unknown]) {
    const response = page.waitForResponse((r) => r.url().endsWith(`/api/contracts/${id}`))
    await page.goto(`/contracts/${id}`)
    expect((await response).status(), 'API status').toBe(404)
    await expect(page.getByRole('heading', { name: NOT_FOUND_TEXT })).toBeVisible()
    views.push(await page.locator('main').innerText())
  }

  // A malformed ID is not sent by the page; the API itself answers it with the same 404.
  expect((await page.request.get('/api/contracts/not-a-uuid')).status()).toBe(404)
  await page.goto('/contracts/not-a-uuid')
  await expect(page.getByRole('heading', { name: NOT_FOUND_TEXT })).toBeVisible()
  views.push(await page.locator('main').innerText())

  expect(views[1]).toBe(views[0])
  expect(views[2]).toBe(views[0])
})

test('5. API responses carry the security headers', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  for (const path of ['/api/me', '/api/contracts?limit=1', '/api/contracts/not-a-uuid']) {
    const response = await page.request.get(path)
    const headers = response.headers()
    expect(headers['cache-control'], path).toContain('no-store')
    expect(headers['x-content-type-options'], path).toBe('nosniff')
    expect(headers['referrer-policy'], path).toBe('no-referrer')
    expect(headers['content-security-policy'], path).toBeTruthy()
    expect(headers['permissions-policy'], path).toBeTruthy()
    expect(headers['x-request-id'], path).toMatch(/^[A-Za-z0-9_-]{1,64}$/)
  }
})

test('6. search, real endpoint: query only in the body; results only from A\'s cities', async ({
  page,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  const cities = new Set((await me(page)).cities.map((city) => city.name_ar))
  page.on('dialog', () => {
    throw new Error('a dialog opened: markup was executed')
  })
  await page.goto('/search')
  // Probe from the page (same origin, so the server's origin check applies as in the app).
  const probe = await page.evaluate(async () => {
    const response = await fetch('/api/search', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ query: 'عقد', limit: 1 }),
    })
    return response.status
  })
  test.skip(
    probe === 404 || probe === 405,
    `POST /api/search answered ${String(probe)}: no search endpoint on this stack (needs PR #17)`,
  )

  const input = page.getByLabel('عبارة البحث')
  await expect(input).toBeEnabled()
  const before = { url: page.url(), title: await page.title() }

  const query = 'عقد <script>'
  await input.fill(query)
  const sent = page.waitForRequest(
    (request) => request.method() === 'POST' && new URL(request.url()).pathname === '/api/search',
  )
  await page.getByRole('button', { name: 'بحث', exact: true }).click()
  const request = await sent
  expect(new URL(request.url()).search).toBe('')
  expect(decodeURIComponent(request.url())).not.toContain('عقد')
  expect(request.postDataJSON()).toEqual({ query, limit: 10, status: 'active' })
  const response = await request.response()
  expect(response?.status()).toBe(200)
  const body = (await response?.json()) as { results: { city_name: string }[] }
  for (const result of body.results) {
    expect(cities.has(result.city_name), `city "${result.city_name}" is one of A's`).toBe(true)
  }
  const region = page.getByRole('region', { name: 'البحث في العقود' })
  await expect(region.getByRole('status')).toContainText('عدد النتائج')
  // With results, every row is rendered; without, the empty state is shown (F-99: the dev
  // database may hold no ingested chunks).
  if (body.results.length > 0) {
    const list = region.getByRole('list', { name: 'نتائج البحث' })
    await expect(list.getByRole('listitem')).toHaveCount(body.results.length)
  } else {
    await expect(region.getByText('لا توجد نتائج.')).toBeVisible()
  }

  expect(page.url()).toBe(before.url)
  expect(await page.title()).toBe(before.title)
  const history: string = await page.evaluate(() => JSON.stringify(window.history.state))
  expect(history).not.toContain('script')
  expect(history).not.toContain('عقد')
  expect(await page.locator('.search__snippet script').count()).toBe(0)

  // Known phrases of the seed (P-16 item F; e2e/README.md, "Search"): one in a city of A, one in
  // a city A cannot read. The first must be found, first; the second must never appear.
  const known = 'صيانة المصاعد الكهربائية'
  await input.fill(known)
  const knownSent = page.waitForResponse(
    (response) => new URL(response.url()).pathname === '/api/search',
  )
  await page.getByRole('button', { name: 'بحث', exact: true }).click()
  const knownBody = (await (await knownSent).json()) as {
    results: { contract_number: string }[]
  }
  expect(knownBody.results[0]?.contract_number).toBe('SYN-0002')
  await expect(
    region.getByRole('list', { name: 'نتائج البحث' }).getByRole('listitem').first(),
  ).toContainText('SYN-0002')
  const foreign = await page.evaluate(async () => {
    const response = await fetch('/api/search', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ query: 'تأمين المبنى ضد الحريق', limit: 20 }),
    })
    return (await response.json()) as { results: { contract_number: string }[] }
  })
  expect(foreign.results.map((result) => result.contract_number)).not.toContain('SYN-0006')

  await input.fill('ب'.repeat(600))
  expect((await input.inputValue()).length).toBe(500)
})

test('7. menus follow permissions (presentation only; the server is the gate)', async ({
  page,
  browser,
  externalRequests,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  const nav = page.getByRole('navigation', { name: NAV })
  await expect(nav.getByRole('link', { name: 'العقود' })).toBeVisible()
  await expect(nav.getByRole('link', { name: 'الإدارة' })).toHaveCount(0)
  for (const path of ['/admin', '/admin/pending', '/admin/cities', '/admin/users']) {
    await page.goto(path)
    await expect(page.getByRole('heading', { name: 'لا تملك صلاحية عرض هذه الصفحة' })).toBeVisible()
    await expect(page.locator('table')).toHaveCount(0)
  }

  const adminContext = await browser.newContext()
  await guardContext(adminContext, externalRequests)
  const adminPage = await adminContext.newPage()
  await signIn(adminPage, userFrom('E2E_ADMIN'))
  const permissions = new Set((await me(adminPage)).permissions)
  await adminPage.getByRole('navigation', { name: NAV }).getByRole('link', { name: 'الإدارة' }).click()
  const tabs = [
    { name: 'العقود بانتظار المدينة', needs: ['contract:assign_city'] },
    { name: 'المدن', needs: ['city:manage'] },
    { name: 'المستخدمون', needs: ['user:manage', 'user:manage_cities'] },
  ]
  for (const tab of tabs) {
    const expected = tab.needs.some((code) => permissions.has(code)) ? 1 : 0
    await expect(adminPage.getByRole('link', { name: tab.name, exact: true })).toHaveCount(expected)
  }
  await adminContext.close()
})

test('8. keyboard: login, menu, citation chip, Escape returns focus', async ({ page }) => {
  const name = await displayNameOf(page, userFrom('E2E_USER_A'))
  await page.goto('/login')
  const loginButton = page.getByRole('button', { name, exact: true })
  await expect(loginButton).toBeVisible()

  async function tabTo(target: ReturnType<typeof page.getByRole>, limit = 40): Promise<void> {
    for (let step = 0; step < limit; step += 1) {
      if (await target.evaluate((element) => element === document.activeElement)) {
        return
      }
      await page.keyboard.press('Tab')
    }
    throw new Error('element not reached with Tab')
  }

  await tabTo(loginButton)
  await page.keyboard.press('Enter')
  const nav = page.getByRole('navigation', { name: NAV })
  await expect(nav).toBeVisible()

  const chatLink = nav.getByRole('link', { name: 'المحادثة' })
  await tabTo(chatLink)
  await page.keyboard.press('Enter')
  const question = page.getByLabel('سؤالك')
  await expect(question).toBeEnabled()
  await question.focus()
  await page.keyboard.type('من يتحمل صيانة المصاعد في العقد؟')
  await tabTo(page.getByRole('button', { name: 'إرسال' }))
  const answered = page.waitForResponse(
    (response) => response.url().endsWith('/api/chat') && response.request().method() === 'POST',
  )
  await page.keyboard.press('Enter')
  // A stack without a chat model (LEASE_LLM_PROVIDER=none) answers 503: the neutral message is
  // the whole check. CI runs the FakeProvider and sets E2E_CHAT_MODEL, so there a 503 fails (F-126).
  if ((await answered).status() === 503) {
    expect(process.env['E2E_CHAT_MODEL'], 'the stack should have a chat model').toBeUndefined()
    await expect(page.getByRole('alert')).toHaveText('المساعد غير متاح حالياً.')
    test.skip(true, 'no chat model configured (LEASE_LLM_PROVIDER); the chip part needs the FakeProvider')
  }

  const chip = page.getByRole('button', { name: /^عرض العقد / }).first()
  await expect(chip).toBeVisible()
  await tabTo(chip)
  await expect(chip).toBeFocused()
  await page.keyboard.press('Enter')
  const panel = page.getByRole('region', { name: 'صفحة العقد' })
  await expect(panel).toBeVisible()
  await expect(panel.getByRole('button', { name: 'إغلاق' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(panel).toHaveCount(0)
  await expect(chip).toBeFocused()
})

test('9. logout ends the session; protected routes and back show no contract data', async ({
  page,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await page.goto('/contracts')
  const firstNumber = (await page.locator('table tbody tr a').first().innerText()).trim()

  await page.getByRole('button', { name: 'تسجيل الخروج' }).click()
  await expect(page.getByRole('heading', { name: 'تسجيل الدخول' })).toBeVisible()
  expect((await page.request.get('/api/me')).status()).toBe(401)

  await page.goto('/contracts')
  await expect(page).toHaveURL(/\/login$/)
  await page.goBack()
  await expect(page.getByRole('heading', { name: 'تسجيل الدخول' })).toBeVisible()
  await expect(page.getByText(firstNumber)).toHaveCount(0)
})

test('10. one failed login shows a generic message', async ({ page }) => {
  // The only intentional failed login in the suite (rate limit: 5 per 15 minutes).
  const name = await displayNameOf(page, userFrom('E2E_INACTIVE'))
  await page.goto('/login')
  const response = page.waitForResponse((r) => r.url().endsWith('/api/auth/dev-login'))
  await page.getByRole('button', { name, exact: true }).click()
  expect((await response).status()).toBe(401)

  const alert = page.getByRole('alert')
  await expect(alert).toHaveText('تعذّر تسجيل الدخول.')
  expect(await alert.innerText()).not.toMatch(/غير موجود|غير نشط|موقوف|exist|inactive/i)
})

// P-19F. Both scenarios change the stack (one contract leaves the queue, one city is added and
// switched off): run them only on a disposable stack (e2e/README.md, "Admin").

/** A suffix that makes names unique per run: upper-case letters and digits. */
const RUN = Date.now().toString(36).toUpperCase()

test('11. admin confirms city, number and terms of a waiting contract in one request', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  // Never skipped: the admin must hold both permissions, and a waiting contract must exist.
  const permissions = (await me(page)).permissions
  expect(permissions).toContain('contract:assign_city')
  expect(permissions).toContain('contract:confirm_terms')
  let created: string | null = null
  const pending = (await (await page.request.get('/api/admin/pending?limit=20')).json()) as { items: unknown[] }
  if (pending.items.length === 0) {
    // The seed's waiting contract was used by an earlier run on this stack.
    expect(dbSetupAllowed(), 'no contract waits on this stack: use a fresh stack, or E2E_DB_SETUP=1 with E2E_COMPOSE_ARGS="-p lease-rag-e2e ..."').toBe(true)
    created = createWaitingContract(`DOC-E2E-${RUN}`)
  }
  try {
    await confirmWaitingContract(page)
  } finally {
    if (created !== null) {
      deleteContract(created)
    }
  }
})

async function confirmWaitingContract(page: Page): Promise<void> {
  await page.goto('/admin/pending')
  const panel = page.getByRole('region', { name: 'العقود بانتظار تأكيد المدينة' })
  const table = panel.getByRole('table', { name: 'عقود بانتظار تأكيد المدينة' })
  await expect(table).toBeVisible()

  const row = table.locator('tbody tr').first()
  const provisional = (await row.locator('td').first().innerText()).trim()
  const city = row.getByLabel('المدينة')
  if ((await city.inputValue()) === '') {
    await city.selectOption({ index: 1 })
  }
  const number = `SYN-E2E-${RUN}`
  await row.getByLabel('رقم العقد').fill(number)

  // Step 2 (P-21): the contract's terms, prefilled from the readings; empty ones are filled or
  // marked «غير مذكور في العقد» so nothing empty is sent.
  await row.getByRole('button', { name: 'متابعة إلى الشروط' }).click()
  const start = page.getByLabel('تاريخ البداية (ميلادي)', { exact: true })
  await expect(start).toBeVisible()
  if ((await start.inputValue()) === '') {
    await start.fill('2025-01-01')
  }
  if ((await page.getByLabel('تاريخ النهاية (ميلادي)', { exact: true }).inputValue()) === '') {
    await page.getByLabel('تاريخ النهاية غير مذكور في العقد').check()
  }
  if ((await page.getByLabel('الأجرة السنوية (ريال)', { exact: true }).inputValue()) === '') {
    await page.getByLabel('الأجرة السنوية غير مذكور في العقد').check()
  }
  const confirm = page.waitForRequest((r) => /\/api\/admin\/pending\/[0-9a-f-]{36}\/confirm$/.test(r.url()))
  const answer = page.waitForResponse((r) => /\/confirm$/.test(r.url()))
  await page.getByRole('button', { name: 'تأكيد العقد مع الشروط' }).click()
  const body = (await confirm).postDataJSON() as Record<string, unknown>
  expect(Object.keys(body).sort()).toEqual(['city_id', 'contract_number', 'terms', 'terms_version'])
  expect(body['contract_number']).toBe(number)
  expect((await answer).status()).toBe(204)

  await expect(panel.getByRole('status').filter({ hasText: number })).toBeVisible()
  await expect(table.getByText(provisional, { exact: true })).toHaveCount(0)

  // A second confirmation of the same contract is refused: it no longer waits.
  const gone = await page.request.post(new URL((await confirm).url()).pathname, {
    data: { city_id: body['city_id'], contract_number: `${number}-2` },
    // The API accepts a change only from a trusted origin, as the browser sends it.
    headers: { Origin: new URL(page.url()).origin },
  })
  expect(gone.status()).toBe(404)
}

test('12. admin adds a city and deactivates it after a confirmation step', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  test.skip(!(await me(page)).permissions.includes('city:manage'), 'the admin user lacks city:manage')
  await page.goto('/admin/cities')
  const panel = page.getByRole('region', { name: 'المدن' })
  const table = panel.getByRole('table', { name: 'قائمة المدن وأسماؤها البديلة' })
  await expect(table).toBeVisible()

  const system = table.locator('tr', { hasText: 'UNASSIGNED' })
  await expect(system).toContainText('للقراءة فقط')
  await expect(system.getByRole('button')).toHaveCount(0)

  const code = `E2E_${RUN}`
  const nameAr = `مدينة اختبار ${RUN}`
  const form = panel.getByRole('form', { name: 'إضافة مدينة' })
  await form.getByLabel('الرمز').fill(code)
  await form.getByLabel('الاسم بالعربية').fill(nameAr)
  await form.getByLabel('الاسم بالإنجليزية').fill(`E2E city ${RUN}`)
  const create = page.waitForRequest((r) => r.url().endsWith('/api/admin/cities') && r.method() === 'POST')
  await form.getByRole('button', { name: 'إضافة المدينة' }).click()
  expect(Object.keys((await create).postDataJSON() as object).sort()).toEqual(['code', 'name', 'name_ar'])
  expect((await (await create).response())?.status()).toBe(201)

  const row = table.locator('tr', { hasText: code })
  await expect(row).toContainText('نشطة')
  await row.getByRole('button', { name: `إيقاف مدينة ${nameAr}` }).click()
  const dialog = row.getByRole('alertdialog')
  await expect(dialog).toContainText('لن تُسند إليها عقود جديدة')
  await page.keyboard.press('Escape')
  await expect(dialog).toHaveCount(0)

  await row.getByRole('button', { name: `إيقاف مدينة ${nameAr}` }).click()
  const patch = page.waitForRequest((r) => r.method() === 'PATCH' && /\/api\/admin\/cities\//.test(r.url()))
  await row.getByRole('button', { name: 'تأكيد الإيقاف' }).click()
  expect((await patch).postDataJSON()).toEqual({ is_active: false })
  await expect(row).toContainText('موقوفة')
  await expect(row).toContainText('لا تُسند إليها عقود جديدة')

  // An inactive city is not offered for confirmation.
  const assignable = (await (await page.request.get('/api/cities')).json()) as {
    items: { code: string }[]
  }
  expect(assignable.items.map((item) => item.code)).not.toContain(code)
})

// P-20F. Scenario 13 changes a seeded user and puts it back; run it on a disposable stack.
test('13. users: deactivate needs a confirmation; cities are granted and removed', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  const permissions = (await me(page)).permissions
  test.skip(!permissions.includes('user:manage') || !permissions.includes('user:manage_cities'), 'the admin user lacks user:manage or user:manage_cities')
  await page.goto('/admin/users')
  const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
  await expect(table).toBeVisible()

  // A user with no city and no management permission (seed: "No-city user (dev)").
  const target = (await table.locator('tbody tr').filter({ hasText: 'لا توجد مدن' }).first().locator('td').first().innerText()).trim()
  const row = () => table.locator('tr', { hasText: target })

  // Grant a city, then remove it: the body is the full set of city IDs.
  await row().getByRole('button', { name: `تعديل المدن للمستخدم ${target}` }).click()
  const group = row().getByRole('group', { name: `مدن ${target}` })
  const first = group.getByRole('checkbox').first()
  const cityName = (await group.locator('label').first().innerText()).trim()
  await first.check()
  const grant = page.waitForRequest((r) => r.method() === 'PATCH' && r.url().includes('/api/admin/users/'))
  await row().getByRole('button', { name: 'حفظ المدن' }).click()
  const granted = (await grant).postDataJSON() as { city_ids: string[] }
  expect(Object.keys(granted)).toEqual(['city_ids'])
  expect(granted.city_ids).toHaveLength(1)
  await expect(row().getByRole('list', { name: `مدن ${target}` })).toContainText(cityName)

  await row().getByRole('button', { name: `تعديل المدن للمستخدم ${target}` }).click()
  await row().getByRole('group', { name: `مدن ${target}` }).getByRole('checkbox', { name: cityName }).uncheck()
  const remove = page.waitForRequest((r) => r.method() === 'PATCH' && r.url().includes('/api/admin/users/'))
  await row().getByRole('button', { name: 'حفظ المدن' }).click()
  expect((await remove).postDataJSON()).toEqual({ city_ids: [] })
  await expect(row()).toContainText('لا توجد مدن')

  // Deactivate after the confirmation step (focus moves into it, Escape returns it), then
  // switch the user on again.
  const off = row().getByRole('button', { name: `إيقاف ${target}` })
  await off.click()
  await expect(row().getByRole('button', { name: 'تأكيد الإيقاف' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(off).toBeFocused()
  await off.click()
  const deactivate = page.waitForResponse((r) => r.request().method() === 'PATCH' && r.url().includes('/api/admin/users/'))
  await row().getByRole('button', { name: 'تأكيد الإيقاف' }).click()
  // The target holds no management permission, so it is never the last user manager.
  expect((await deactivate).status()).toBe(200)
  // Focus moves to the outcome message: the row it was in is rebuilt by the reload.
  await expect(page.getByRole('status').filter({ hasText: `أُوقف ${target}.` })).toBeFocused()
  await expect(row().locator('td').nth(1)).toHaveText('غير نشط')
  await row().getByRole('button', { name: `تفعيل ${target}` }).click()
  await expect(row().locator('td').nth(1)).toHaveText('نشط')
})

test('14. the admin cannot switch themself off: one neutral message', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  const name = (await page.request.get('/api/me').then((r) => r.json()) as { display_name: string }).display_name
  await page.goto('/admin/users')
  const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
  // Wait for the list itself before deciding to skip: the table appears only once it is loaded.
  await expect(table).toBeVisible()
  const row = table.locator('tr', { hasText: name })
  test.skip((await row.count()) === 0, 'the admin is not in the user list')
  await row.getByRole('button', { name: `إيقاف ${name}` }).click()
  const answer = page.waitForResponse((r) => r.request().method() === 'PATCH')
  await row.getByRole('button', { name: 'تأكيد الإيقاف' }).click()
  // The server refuses a change to oneself (403); a last-manager conflict would be a 409.
  const status = (await answer).status()
  expect([403, 409]).toContain(status)
  await expect(row.getByRole('alert')).toHaveText(
    status === 403
      ? 'رفض الخادم التغيير: لا تملك الصلاحية، أو أن الحساب حسابك أنت.'
      : 'لا يمكن تنفيذ التغيير: لن يبقى أي مستخدم نشط يستطيع إدارة المستخدمين.',
  )
  await expect(row.locator('td').nth(1)).toHaveText('نشط')
})

test('15. needs-attention renders a table or the empty state', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  const answer = page.waitForResponse((r) => r.url().includes('/api/admin/needs-attention'))
  await page.goto('/admin/attention')
  const response = await answer
  expect(response.status()).toBe(200)
  const body = (await response.json()) as { items: { contract_number: string }[] }
  const region = page.getByRole('region', { name: 'نسخ بحاجة إلى متابعة' })
  if (body.items.length === 0) {
    await expect(region.getByText('لا توجد نسخ بحاجة إلى متابعة.')).toBeVisible()
  } else {
    const table = region.getByRole('table', { name: 'نسخ بحاجة إلى متابعة' })
    await expect(table.locator('tbody tr')).toHaveCount(body.items.length)
    await expect(table.getByRole('columnheader')).toHaveCount(5)
  }
})

test('16. previous versions are shown only with contract:assign_city', async ({ page, browser, externalRequests }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  expect((await me(page)).permissions).not.toContain('contract:assign_city')
  await page.goto('/contracts')
  const link = page.locator('table tbody tr a').first()
  const href = (await link.getAttribute('href')) ?? ''
  const versionsCalls: string[] = []
  page.on('request', (r) => {
    if (r.url().includes('/versions')) versionsCalls.push(r.url())
  })
  await link.click()
  await expect(page.getByText('بداية السريان')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'نسخ المستند' })).toHaveCount(0)
  expect(versionsCalls).toEqual([])
  // The server is the gate: asked directly, it refuses user A.
  expect([403, 404]).toContain((await page.request.get(`/api${href}/versions`)).status())

  const adminContext = await browser.newContext()
  await guardContext(adminContext, externalRequests)
  const admin = await adminContext.newPage()
  await signIn(admin, userFrom('E2E_ADMIN'))
  test.skip(!(await me(admin)).permissions.includes('contract:assign_city'), 'the admin lacks contract:assign_city')
  await admin.goto(href)
  await expect(admin.getByRole('heading', { name: 'نسخ المستند' })).toBeVisible()
  await expect(admin.getByRole('list', { name: 'نسخ المستند' }).getByRole('listitem').first()).toContainText('النسخة الحالية')
  await adminContext.close()
})

test('17. chat on the real API: a cited answer streams, the chip opens the passage', async ({ page }) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await page.goto('/chat')
  const question = page.getByLabel('سؤالك')
  await expect(question).toBeEnabled()
  // No mock badge: the answer comes from POST /api/chat (the backend's FakeProvider in E2E).
  await expect(page.getByRole('note')).toHaveCount(0)

  const answered = page.waitForResponse(
    (response) => response.url().endsWith('/api/chat') && response.request().method() === 'POST',
  )
  await question.fill('من يتحمل صيانة المصاعد في العقد؟')
  await page.getByRole('button', { name: 'إرسال' }).click()
  const response = await answered
  expect(new URL(response.url()).search).toBe('')
  if (response.status() === 503) {
    // No chat model on this stack: the neutral message, no retry. CI has one, so a 503 fails (F-126).
    expect(process.env['E2E_CHAT_MODEL'], 'the stack should have a chat model').toBeUndefined()
    await expect(page.getByRole('alert')).toHaveText('المساعد غير متاح حالياً.')
    test.skip(true, 'no chat model configured (LEASE_LLM_PROVIDER); the answer part needs the FakeProvider')
  }
  expect(response.status()).toBe(200)
  expect(response.headers()['content-type']).toContain('text/event-stream')
  expect(new URL(response.url()).search).toBe('')

  const chip = page.getByRole('button', { name: /^عرض العقد / }).first()
  await expect(chip).toBeVisible()
  await expect(page.getByRole('button', { name: 'إيقاف' })).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await chip.click()
  const panel = page.getByRole('region', { name: 'صفحة العقد' })
  await expect(panel.locator('.contract-panel__text')).not.toBeEmpty()
  await expect(panel.getByRole('link', { name: 'فتح العقد' })).toHaveAttribute('href', /^\/contracts\/[0-9a-f-]{36}$/)
  await page.keyboard.press('Escape')

  // A question no visible contract answers: the "no information" sentence, as a normal answer.
  await question.fill('ما لون الطائرة الورقية زرقاء؟')
  await page.getByRole('button', { name: 'إرسال' }).click()
  const answers = page.locator('.message--assistant')
  await expect(answers).toHaveCount(2)
  await expect(answers.nth(1).locator('.message__cursor')).toHaveCount(0)
  // The exact sentence of NO_INFORMATION (src/lease_rag/chat/grounding.py), with no citation.
  await expect(answers.nth(1).locator('.message__text')).toHaveText('لا توجد معلومات كافية في العقود المتاحة لك.')
  await expect(answers.nth(1).getByRole('button', { name: /^عرض العقد / })).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('18. a session survives clicks across screens and a chat question (no logout)', async ({ page }) => {
  // The project lead's local test (2026-12-20): every click led back to the login page. The cause
  // was the database test suite wiping sessions on the same database; the suite now refuses an
  // unmarked database. This scenario keeps the user journey itself covered.
  await signIn(page, userFrom('E2E_USER_A'))
  // From here on (the anonymous /api/me before the login is expected), no request may be 401.
  const unauthorized: string[] = []
  page.on('response', (response) => {
    if (response.url().includes('/api/') && response.status() === 401) {
      unauthorized.push(new URL(response.url()).pathname)
    }
  })
  const nav = page.getByRole('navigation', { name: NAV })
  const signedIn = async () => {
    await expect(page.getByRole('button', { name: 'تسجيل الخروج' })).toBeVisible()
    expect(new URL(page.url()).pathname).not.toBe('/login')
  }

  await nav.getByRole('link', { name: 'العقود' }).click()
  const link = page.locator('table tbody tr a').first()
  await expect(link).toBeVisible()
  await signedIn()
  await link.click()
  await expect(page.locator('dl.fields')).toBeVisible()
  await signedIn()
  await nav.getByRole('link', { name: 'العقود' }).click()
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  await signedIn()
  await nav.getByRole('link', { name: 'البحث' }).click()
  await signedIn()

  await nav.getByRole('link', { name: 'المحادثة' }).click()
  const question = page.getByLabel('سؤالك')
  await expect(question).toBeEnabled()
  const answered = page.waitForResponse(
    (response) => response.url().endsWith('/api/chat') && response.request().method() === 'POST',
  )
  await question.fill('من يتحمل صيانة المصاعد في العقد؟')
  await page.getByRole('button', { name: 'إرسال' }).click()
  const status = (await answered).status()
  if (status === 503) {
    // No chat model on this stack; CI runs the FakeProvider and sets E2E_CHAT_MODEL (F-126).
    expect(process.env['E2E_CHAT_MODEL'], 'the stack should have a chat model').toBeUndefined()
  } else {
    expect(status).toBe(200)
    await expect(page.getByRole('button', { name: /^عرض العقد / }).first()).toBeVisible()
  }
  await signedIn()
  await nav.getByRole('link', { name: 'العقود' }).click()
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  await signedIn()
  expect(unauthorized, 'no request was answered 401').toEqual([])
})
