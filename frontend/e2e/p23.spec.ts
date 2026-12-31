// P-23 against the real API (backend part 1, migration 0036): the full contracts table, the `q`
// search on the reader list, the upload grant (`can_upload`) and the target picker, each with a
// city user who must not see another city. Changes one seeded user (user A gets the right to
// upload and loses it again); run it on a disposable stack. Synthetic data only.
import type { Browser, Page, Response } from '@playwright/test'
import { displayNameOf, expect, guardContext, me, signIn, test, userFrom } from './support'

const NAV = 'التنقل الرئيسي'
const NO_ACCESS = 'لا تملك صلاحية عرض هذه الصفحة'

interface Listed {
  readonly id: string
  readonly contract_number: string
  readonly city: { readonly id: string; readonly name_ar: string } | null
}

/** The address of the page never carries what was typed (AGENTS.md, the `q` exception). */
function expectCleanAddress(page: Page): void {
  const url = new URL(page.url())
  expect(url.search, 'the address of the page has no query').toBe('')
  expect(url.hash).toBe('')
}

/** A contract only user B may read, read in B's own browser context. */
async function contractOfB(browser: Browser, external: string[]): Promise<Listed> {
  const context = await browser.newContext()
  await guardContext(context, external)
  const page = await context.newPage()
  await signIn(page, userFrom('E2E_USER_B'))
  const response = await page.request.get('/api/contracts?limit=1&view=current')
  expect(response.status()).toBe(200)
  const first = ((await response.json()) as { items: Listed[] }).items[0]
  await context.close()
  if (first === undefined) {
    throw new Error('user B reads no contract on this stack')
  }
  return first
}

// What the page asked the API and how each request ended, printed only when a scenario fails. CI
// keeps no trace, so this is what a failure there leaves behind. Paths, statuses and the names of
// the parameters only: no value of `q`, no body.
const asked: string[] = []
test.beforeEach(({ page }) => {
  asked.length = 0
  const started = Date.now()
  const note = (kind: string, address: string, detail = ''): void => {
    const url = new URL(address)
    if (url.pathname.startsWith('/api/')) {
      const names = [...url.searchParams.keys()].join(',')
      asked.push(`${String(Date.now() - started).padStart(6)} ms ${kind} ${url.pathname} [${names}] ${detail}`)
    }
  }
  page.on('request', (request) => {
    note('asked', request.url(), request.method())
  })
  page.on('response', (response) => {
    note('answered', response.url(), `${String(response.status())} length=${response.headers()['content-length'] ?? 'none'}`)
  })
  page.on('requestfinished', (request) => {
    note('finished', request.url())
  })
  page.on('requestfailed', (request) => {
    note('failed', request.url(), request.failure()?.errorText ?? '')
  })
})
test.afterEach(async ({ page }, testInfo) => {
  if (testInfo.status === testInfo.expectedStatus) {
    return
  }
  const rows = await page.locator('table tbody tr').count().catch(() => -1)
  const busy = await page.locator('[aria-busy="true"]').count().catch(() => -1)
  console.log(`${testInfo.title}\n  rows shown: ${String(rows)}, busy regions: ${String(busy)}\n  ${asked.join('\n  ')}`)
})

/**
 * The body of an answer the page received, read only after its status was checked: a refusal
 * (a 429 of the general limit, for one) then fails here by its status, not by a missing body.
 */
async function bodyOf<T>(answer: Promise<Response>): Promise<T> {
  const response = await answer
  expect(response.status(), `${new URL(response.url()).pathname} answered`).toBe(200)
  return (await response.json()) as T
}

/** The first contract of the view the lists open on: they search in it. */
async function firstContract(page: Page): Promise<Listed> {
  const response = await page.request.get('/api/contracts?limit=1&view=current')
  expect(response.status()).toBe(200)
  const first = ((await response.json()) as { items: Listed[] }).items[0]
  if (first === undefined) {
    throw new Error('this user reads no contract on this stack')
  }
  return first
}

test('19. the full contracts table: every city for the administrator, filters sent as typed', async ({
  page,
  browser,
  externalRequests,
}) => {
  const ofB = await contractOfB(browser, externalRequests)
  await signIn(page, userFrom('E2E_ADMIN'))
  test.skip(
    !(await me(page)).permissions.includes('contract:read_details'),
    'the admin user lacks contract:read_details',
  )

  await page.getByRole('navigation', { name: NAV }).getByRole('link', { name: 'الإدارة' }).click()
  // The page also asks whether there is an upcoming contract (`view=upcoming`); that is not the table.
  const first = page.waitForResponse((r) => {
    const url = new URL(r.url())
    return url.pathname === '/api/admin/contracts' && url.searchParams.get('view') === 'current'
  })
  await page.getByRole('link', { name: 'كل العقود', exact: true }).click()
  const answer = await first
  expect(answer.status()).toBe(200)
  const body = (await answer.json()) as { items: Listed[]; total: number; next_cursor: string | null }
  expect(body.items.length).toBeGreaterThan(0)
  expect(body.total).toBeGreaterThanOrEqual(body.items.length)

  const table = page.getByRole('table', { name: 'كل العقود بتفاصيلها' })
  await expect(table.locator('tbody tr')).toHaveCount(body.items.length)
  // The server's total is shown, not a count made here.
  await expect(page.getByText(/عدد العقود المطابقة: [٠-٩٬]+، المعروض منها: [٠-٩٬]+/)).toBeVisible()

  // The administrator finds user B's contract by its number: `q` travels in the request only.
  const form = page.getByRole('form', { name: 'ترشيح العقود وترتيبها' })
  const filtered = page.waitForResponse((r) => new URL(r.url()).searchParams.get('q') === ofB.contract_number)
  await form.getByRole('searchbox').fill(ofB.contract_number)
  await form.getByRole('button', { name: 'تطبيق' }).click()
  const found = await bodyOf<{ items: Listed[]; total: number }>(filtered)
  expect(found.items.map((item) => item.id)).toContain(ofB.id)
  await expect(table.locator('tbody tr', { hasText: ofB.contract_number }).first()).toBeVisible()
  expectCleanAddress(page)

  // The city filter sends the city's ID, and every row returned is in that city.
  if (ofB.city !== null) {
    const byCity = page.waitForResponse((r) => new URL(r.url()).searchParams.get('city_id') === ofB.city?.id)
    await form.getByRole('searchbox').fill('')
    await form.getByRole('combobox').first().selectOption({ label: ofB.city.name_ar })
    await form.getByRole('button', { name: 'تطبيق' }).click()
    const inCity = await bodyOf<{ items: Listed[] }>(byCity)
    expect(inCity.items.length).toBeGreaterThan(0)
    for (const item of inCity.items) {
      expect(item.city?.id).toBe(ofB.city.id)
    }
    expectCleanAddress(page)
  }

  // A parameter the route does not know is refused, as the contract says.
  expect((await page.request.get('/api/admin/contracts?limit=20&unknown=1')).status()).toBe(422)
})

test('20. a city user gets neither the contracts tab nor the table, from the page or the API', async ({
  page,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  expect((await me(page)).permissions).not.toContain('contract:read_details')

  const asked: string[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/admin/contracts') {
      asked.push(request.url())
    }
  })
  await page.goto('/admin/contracts')
  await expect(page.getByRole('heading', { name: NO_ACCESS })).toBeVisible()
  await expect(page.locator('table')).toHaveCount(0)
  await expect(page.getByRole('link', { name: 'كل العقود', exact: true })).toHaveCount(0)
  // The page does not ask, and the server refuses when asked directly.
  expect(asked).toEqual([])
  expect((await page.request.get('/api/admin/contracts?limit=20')).status()).toBe(403)
})

test('21. the search on the reader list never finds a contract of another city', async ({ page, browser, externalRequests }) => {
  const ofB = await contractOfB(browser, externalRequests)
  await signIn(page, userFrom('E2E_USER_A'))
  const own = await firstContract(page)
  expect(own.contract_number).not.toBe(ofB.contract_number)

  await page.goto('/contracts')
  await expect(page.locator('table tbody tr').first()).toBeVisible()
  const search = page.getByRole('search').getByRole('searchbox')

  // B's number: the server returns nothing, and the list says so.
  const foreign = page.waitForResponse((r) => new URL(r.url()).searchParams.get('q') === ofB.contract_number)
  await search.fill(ofB.contract_number)
  await search.press('Enter')
  const nothing = await foreign
  expect(nothing.status()).toBe(200)
  expect(((await nothing.json()) as { items: Listed[] }).items).toEqual([])
  await expect(page.getByText('لا توجد عقود مطابقة.')).toBeVisible()
  await expect(page.locator('table')).toHaveCount(0)
  expectCleanAddress(page)

  // A's own number is found, and every row is in one of A's cities.
  const cities = new Set((await me(page)).cities.map((city) => city.name_ar))
  const mine = page.waitForResponse((r) => new URL(r.url()).searchParams.get('q') === own.contract_number)
  await search.fill(own.contract_number)
  await search.press('Enter')
  const matching = (await bodyOf<{ items: Listed[] }>(mine)).items
  expect(matching.map((item) => item.id)).toContain(own.id)
  const rows = page.locator('table tbody tr')
  await expect(rows.filter({ hasText: own.contract_number }).first()).toBeVisible()
  // The cities are read from the rows of this answer, not from a list still being drawn.
  await expect(rows).toHaveCount(matching.length)
  for (const city of await rows.locator('td:nth-child(2)').allInnerTexts()) {
    expect(cities.has(city.trim()), `city "${city}" is one of A's cities`).toBe(true)
  }
  expectCleanAddress(page)

  // An empty search brings the whole list back.
  await search.fill('')
  await search.press('Enter')
  await expect(rows.first()).toBeVisible()
})

test('22. the upload grant: given to a city user, used for a target in their cities only, taken away', async ({
  page,
  browser,
  externalRequests,
}) => {
  const userA = userFrom('E2E_USER_A')
  const ofB = await contractOfB(browser, externalRequests)
  await signIn(page, userFrom('E2E_ADMIN'))
  const adminMe = await me(page)
  test.skip(
    !adminMe.permissions.includes('user:manage') || !adminMe.permissions.includes('contract:upload'),
    'the admin user cannot give the right to upload',
  )
  const target = await displayNameOf(page, userA)
  const listed = (await (await page.request.get('/api/admin/users')).json()) as {
    items: { id: string; display_name: string; can_upload: boolean; roles: string[] }[]
  }
  const id = listed.items.find((item) => item.display_name === target)?.id
  expect(id).toBeDefined()
  const origin = new URL(page.url()).origin

  await page.goto('/admin/users')
  const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
  await page.getByRole('searchbox', { name: 'بحث بالاسم أو الدور' }).fill(target)
  const row = table.locator('tr', { hasText: target })
  await expect(row).toHaveCount(1)

  try {
    // Given with exactly {can_upload: true}.
    const grant = page.waitForRequest((r) => r.method() === 'PATCH')
    const granted = page.waitForResponse((r) => r.request().method() === 'PATCH')
    await row.getByRole('button', { name: `منح صلاحية الرفع للمستخدم ${target}` }).click()
    expect((await grant).postDataJSON()).toEqual({ can_upload: true })
    expect((await granted).status()).toBe(200)
    await expect(row.getByText('يرفع العقود', { exact: true })).toBeVisible()

    // User A, in a browser context of their own, now has the screen and the menu item.
    const contextA = await browser.newContext()
    await guardContext(contextA, externalRequests)
    const pageA = await contextA.newPage()
    await signIn(pageA, userA)
    const meA = await me(pageA)
    expect(meA.permissions).toContain('contract:upload')
    const own = await firstContract(pageA)
    // The user's own list is the real route: nothing is stubbed in this scenario.
    expect((await pageA.request.get('/api/uploads?limit=20')).status()).toBe(200)
    await pageA.getByRole('navigation', { name: NAV }).getByRole('link', { name: 'رفع العقود' }).click()
    const form = pageA.getByRole('form', { name: 'رفع عقد' })
    // A new contract goes into exactly the cities of /me.
    // The options are read only once the screen has drawn them: `allInnerTexts` does not wait,
    // and on a slow machine it answered an empty list before the route had rendered.
    const options = form.getByRole('combobox').locator('option')
    await expect(options).toHaveCount(meA.cities.length + 1)
    const offered = await options.allInnerTexts()
    expect(offered.slice(1).sort()).toEqual(meA.cities.map((city) => city.name_ar).sort())

    await form.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' }).check()
    const picker = form.getByRole('group', { name: 'العقد المستهدف' })
    const field = picker.getByRole('searchbox')
    const isTargetSearch = (text: string) => (r: { url(): string }) => {
      const url = new URL(r.url())
      return url.searchParams.get('scope') === 'upload_target' && url.searchParams.get('q') === text
    }

    // B's contract is no target for A.
    const foreign = pageA.waitForResponse(isTargetSearch(ofB.contract_number))
    await field.fill(ofB.contract_number)
    await field.press('Enter')
    const nothing = await foreign
    expect(nothing.status()).toBe(200)
    expect(((await nothing.json()) as { items: Listed[] }).items).toEqual([])
    await expect(picker.getByText('لا يوجد عقد مطابق يمكنك الرفع إليه.')).toBeVisible()
    await expect(picker.getByRole('radio')).toHaveCount(0)

    // A's own contract is.
    const mine = pageA.waitForResponse(isTargetSearch(own.contract_number))
    await field.fill(own.contract_number)
    await field.press('Enter')
    const targets = (await bodyOf<{ items: Listed[] }>(mine)).items
    expect(targets.map((item) => item.id)).toContain(own.id)
    const cityIds = new Set(targets.map((item) => item.city?.id))
    expect(cityIds.has(ofB.city?.id)).toBe(false)
    await picker.getByRole('radio', { name: new RegExp(own.contract_number) }).first().check()
    expectCleanAddress(pageA)
    await contextA.close()

    // Taken away only after the confirmation step, with exactly {can_upload: false}.
    await row.getByRole('button', { name: `سحب صلاحية الرفع من ${target}` }).click()
    await expect(row.getByText(/لن يتمكن من الرفع/)).toBeVisible()
    const revoke = page.waitForRequest((r) => r.method() === 'PATCH')
    const revoked = page.waitForResponse((r) => r.request().method() === 'PATCH')
    await row.getByRole('button', { name: 'تأكيد السحب' }).click()
    expect((await revoke).postDataJSON()).toEqual({ can_upload: false })
    expect((await revoked).status()).toBe(200)
    await expect(row.getByRole('button', { name: `منح صلاحية الرفع للمستخدم ${target}` })).toBeVisible()

    // A new session of user A has neither the permission nor the screen.
    const after = await browser.newContext()
    await guardContext(after, externalRequests)
    const pageAfter = await after.newPage()
    await signIn(pageAfter, userA)
    expect((await me(pageAfter)).permissions).not.toContain('contract:upload')
    await expect(pageAfter.getByRole('navigation', { name: NAV }).getByRole('link', { name: 'رفع العقود' })).toHaveCount(0)
    await pageAfter.goto('/uploads')
    await expect(pageAfter.getByRole('heading', { name: NO_ACCESS })).toBeVisible()
    await after.close()
  } finally {
    // Always leave the seed user without the right (idempotent when the steps above did it).
    await page.request.patch(`/api/admin/users/${id ?? ''}`, {
      data: { can_upload: false },
      headers: { Origin: origin },
    })
  }
})

test('23. an administrator is not shown as unable to upload', async ({ page }) => {
  await signIn(page, userFrom('E2E_ADMIN'))
  const adminMe = await me(page)
  test.skip(!adminMe.permissions.includes('user:manage'), 'the admin user lacks user:manage')
  const listed = (await (await page.request.get('/api/admin/users')).json()) as {
    items: { display_name: string; can_upload: boolean; roles: string[] }[]
  }
  // `can_upload` reports the uploader role only: an administrator without it answers false.
  const administrator = listed.items.find((item) => item.roles.includes('administrator') && !item.can_upload)
  test.skip(administrator === undefined, 'no administrator without the uploader role on this stack')

  await page.goto('/admin/users')
  const table = page.getByRole('table', { name: 'المستخدمون والمدن المسندة إليهم' })
  const row = table.locator('tr', { hasText: administrator?.display_name ?? '' })
  await expect(row).toHaveCount(1)
  await expect(row.getByText('الرفع ضمن دور مسؤول النظام')).toBeVisible()
  await expect(row.getByRole('button', { name: /صلاحية الرفع/ })).toHaveCount(0)
})

/** The users as the administrator sees them, read in the administrator's own browser context. */
async function usersAsAdmin(browser: Browser, external: string[]): Promise<{ id: string; can_upload: boolean; roles: string[] }[]> {
  const context = await browser.newContext()
  await guardContext(context, external)
  const page = await context.newPage()
  await signIn(page, userFrom('E2E_ADMIN'))
  const response = await page.request.get('/api/admin/users')
  expect(response.status()).toBe(200)
  const listed = (await response.json()) as { items: { id: string; can_upload: boolean; roles: string[] }[] }
  await context.close()
  return listed.items
}

test('24. a city user cannot give the right to upload through the API', async ({ page, browser, externalRequests }) => {
  // The page offers that user no control; the server is the gate. The target is a user that
  // exists and cannot upload: a refusal for an unknown ID would say nothing about the permission.
  const target = (await usersAsAdmin(browser, externalRequests)).find((item) => !item.can_upload && !item.roles.includes('administrator'))
  test.skip(target === undefined, 'no user without the right to upload on this stack')
  const id = target?.id ?? ''

  await signIn(page, userFrom('E2E_USER_A'))
  const origin = new URL(page.url()).origin
  const asCityUser = await page.request.patch(`/api/admin/users/${id}`, {
    data: { can_upload: true },
    headers: { Origin: origin },
  })
  expect(asCityUser.status()).toBe(403)
  expect((await me(page)).permissions).not.toContain('contract:upload')
  // Nothing changed for the target either.
  const after = (await usersAsAdmin(browser, externalRequests)).find((item) => item.id === id)
  expect(after?.can_upload).toBe(false)
})
