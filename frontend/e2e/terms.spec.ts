// P-21 against the real API: the administrator confirms terms, marks values «غير مذكور في العقد»,
// corrects a confirmed value with a reason, and meets a 409 when the version is stale. Runs on the
// seeded synthetic contracts and never skips: the admin must hold contract:confirm_terms.
// The first confirmation from the city queue is app.spec.ts test 11.
import type { APIResponse, Page } from '@playwright/test'
import { expect, me, signIn, test, userFrom } from './support'

const TERMS_PUT = /\/api\/admin\/contracts\/([0-9a-f-]{36})\/terms$/

interface TermsBody {
  readonly start_date: string
  readonly end_date: string | null
  readonly annual_rent: number | null
  readonly start_hijri: string | null
  readonly end_hijri: string | null
  readonly end_not_stated: boolean
  readonly rent_not_stated: boolean
}

interface TermsAnswer {
  readonly contract_number: string
  readonly confirmed: TermsBody | null
  readonly version: string
}

const origin = (page: Page): { Origin: string } => ({ Origin: new URL(page.url()).origin })

async function termsOf(page: Page, id: string): Promise<TermsAnswer> {
  const response = await page.request.get(`/api/admin/contracts/${id}/terms`)
  expect(response.status()).toBe(200)
  return (await response.json()) as TermsAnswer
}

/** Confirms terms through the API (as another administrator would). */
async function putTerms(page: Page, id: string, terms: TermsBody, version: string, reason?: string): Promise<APIResponse> {
  return page.request.put(`/api/admin/contracts/${id}/terms`, {
    data: reason === undefined ? { terms, version } : { terms, version, reason },
    headers: origin(page),
  })
}

// The contract whose rent these tests confirm and change: the seed's DAMMAM contract, which
// city_a cannot read. agentic.spec.ts asks as city_a and expects no rent among its contracts, so
// a rent set here must never be in city_a's reach.
const RENT_CONTRACT = 'SYN-0007'

async function rentContractId(page: Page): Promise<string> {
  const list = (await (await page.request.get('/api/contracts?limit=50')).json()) as {
    items: { id: string; contract_number: string }[]
  }
  const item = list.items.find((row) => row.contract_number === RENT_CONTRACT)
  expect(item, `the seed has ${RENT_CONTRACT}`).toBeDefined()
  return item?.id ?? ''
}

const BASE: TermsBody = {
  start_date: '2025-01-01',
  end_date: '2025-12-31',
  annual_rent: 50000,
  start_hijri: null,
  end_hijri: null,
  end_not_stated: false,
  rent_not_stated: false,
}

test.describe('P-21 contract terms (real API)', () => {
  // The API allows 120 requests a minute per user in a fixed window (rate_limit_api_per_minute;
  // hit_rate_limit). Earlier specs use the same admin and can leave little of the window, so wait
  // 61 s once: a window is at most 60 s old, so the first request after the wait opens a new one
  // and the three tests below run in a fresh budget. The CI agentic step waits the same way. This
  // retries nothing and hides no failure.
  test.beforeAll(async () => {
    test.setTimeout(90_000)
    await new Promise((resolve) => setTimeout(resolve, 61_000))
  })

  test.beforeEach(async ({ page }) => {
    await signIn(page, userFrom('E2E_ADMIN'))
    expect((await me(page)).permissions).toContain('contract:confirm_terms')
  })

  test('first confirmation from the queue with end date and rent «غير مذكور في العقد»', async ({ page }) => {
    await page.goto('/admin/terms')
    const table = page.getByRole('table', { name: 'العقود بانتظار تأكيد الشروط' })
    await expect(table, 'a contract waits for its terms (fresh seed)').toBeVisible()
    const row = table.locator('tbody tr', { hasText: 'بانتظار التأكيد' }).first()
    await row.getByRole('button', { name: /^مراجعة شروط العقد / }).click()

    const start = page.getByLabel('تاريخ البداية (ميلادي)', { exact: true })
    await expect(start).toBeVisible()
    if ((await start.inputValue()) === '') {
      await start.fill('2025-01-01')
    }
    await page.getByLabel('تاريخ النهاية غير مذكور في العقد').check()
    await page.getByLabel('الأجرة السنوية غير مذكور في العقد').check()
    // The seeded contracts have a gray placeholder picture of every page (no PDF to render).
    const pageImage = page.getByRole('complementary', { name: 'صفحات العقد' }).getByRole('img', { name: /^صورة الصفحة / })
    await expect(pageImage).toBeVisible()
    expect(await pageImage.evaluate((image: HTMLImageElement) => image.naturalWidth > 0)).toBe(true)

    const put = page.waitForRequest((r) => r.method() === 'PUT' && TERMS_PUT.test(r.url()))
    const answer = page.waitForResponse((r) => r.request().method() === 'PUT' && TERMS_PUT.test(r.url()))
    await page.getByRole('button', { name: 'تأكيد الشروط' }).click()
    const body = (await put).postDataJSON() as { terms: TermsBody; version: string; reason?: string }
    expect(Object.keys(body).sort()).toEqual(['terms', 'version'])
    expect(body.terms).toMatchObject({ end_date: null, end_not_stated: true, annual_rent: null, rent_not_stated: true })
    expect((await answer).status()).toBe(204)
    await expect(page.getByRole('status').filter({ hasText: /حُفظت شروط العقد/ })).toBeVisible()

    const id = TERMS_PUT.exec((await put).url())?.[1] ?? ''
    const stored = await termsOf(page, id)
    expect(stored.confirmed).toMatchObject({ end_date: null, end_not_stated: true, annual_rent: null, rent_not_stated: true })
    // The contracts list now shows the confirmed values: nothing unconfirmed, no end date.
    const contract = (await (await page.request.get(`/api/contracts/${id}`)).json()) as {
      effective_to: string | null
      unconfirmed: string[]
    }
    expect(contract).toMatchObject({ effective_to: null, unconfirmed: [] })
  })

  test('correcting a confirmed value needs a reason, and the reason is sent', async ({ page }) => {
    const id = await rentContractId(page)
    const before = await termsOf(page, id)
    // Make sure the contract has confirmed terms (as another administrator would have).
    const confirmed = before.confirmed ?? BASE
    if (before.confirmed === null) {
      expect((await putTerms(page, id, BASE, before.version)).status()).toBe(204)
    }
    const newRent = (confirmed.annual_rent ?? 0) + 1000

    await page.goto(`/admin/terms?contract=${id}`)
    const rent = page.getByLabel('الأجرة السنوية (ريال)', { exact: true })
    await expect(page.getByRole('button', { name: 'حفظ' })).toBeVisible()
    if (await page.getByLabel('الأجرة السنوية غير مذكور في العقد').isChecked()) {
      await page.getByLabel('الأجرة السنوية غير مذكور في العقد').uncheck()
    }
    await rent.fill(String(newRent))
    await page.getByRole('button', { name: 'حفظ' }).click()
    await expect(page.getByText(/تغيير قيمة مؤكدة يحتاج سببًا من/)).toBeVisible()

    await page.getByLabel(/سبب التعديل/).fill('تصحيح الأجرة من الملحق (اختبار تجريبي)')
    const put = page.waitForRequest((r) => r.method() === 'PUT' && TERMS_PUT.test(r.url()))
    const answer = page.waitForResponse((r) => r.request().method() === 'PUT' && TERMS_PUT.test(r.url()))
    await page.getByRole('button', { name: 'حفظ' }).click()
    const body = (await put).postDataJSON() as { terms: TermsBody; reason?: string }
    expect(body.reason).toBe('تصحيح الأجرة من الملحق (اختبار تجريبي)')
    expect((await answer).status()).toBe(204)
    expect((await termsOf(page, id)).confirmed?.annual_rent).toBe(newRent)
  })

  test('a stale version is a 409: the screen reloads the values and never resends', async ({ page }) => {
    const id = await rentContractId(page)
    await page.goto(`/admin/terms?contract=${id}`)
    const submit = page.getByRole('button', { name: /^(تأكيد الشروط|حفظ)$/ })
    await expect(submit).toBeVisible()
    const shown = await termsOf(page, id)

    // Another administrator confirms in between: the version the screen holds becomes stale.
    const other: TermsBody = { ...BASE, annual_rent: 77777 }
    const first = shown.confirmed === null ? undefined : 'تغيير من مسؤول آخر (اختبار تجريبي)'
    expect((await putTerms(page, id, other, shown.version, first)).status()).toBe(204)

    const puts: string[] = []
    page.on('request', (r) => {
      if (r.method() === 'PUT' && TERMS_PUT.test(r.url())) {
        puts.push(r.url())
      }
    })
    const start = page.getByLabel('تاريخ البداية (ميلادي)', { exact: true })
    if ((await start.inputValue()) === '') {
      await start.fill('2025-01-01')
    }
    for (const label of ['تاريخ النهاية', 'الأجرة السنوية']) {
      const field = page.getByLabel(`${label} (ميلادي)`).or(page.getByLabel(`${label} (ريال)`))
      if ((await field.inputValue()) === '' && !(await page.getByLabel(`${label} غير مذكور في العقد`).isChecked())) {
        await page.getByLabel(`${label} غير مذكور في العقد`).check()
      }
    }
    const reason = page.getByLabel(/سبب التعديل/)
    if (await reason.isVisible()) {
      await reason.fill('سبب تجريبي للاختبار')
    }
    const answer = page.waitForResponse((r) => r.request().method() === 'PUT' && TERMS_PUT.test(r.url()))
    await submit.click()
    expect((await answer).status()).toBe(409)
    await expect(page.getByRole('alert').filter({ hasText: 'تغيّر هذا العقد منذ فتحه' })).toBeVisible()
    // Reloaded: the other administrator's value is shown, and nothing was sent again.
    await expect(page.getByLabel('الأجرة السنوية (ريال)', { exact: true })).toHaveValue('77777')
    expect(puts).toHaveLength(1)
  })
})
