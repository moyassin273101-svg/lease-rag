// Contract terms screen (P-21): axe on the queue and on the editor with the page panel beside
// the values, every API answer mocked (the documented shapes of docs/design/frontend-api-needs.md,
// "Contract terms"). Needs no backend data. The end-to-end flow against the real API follows once
// the backend PR is merged. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page, Route } from '@playwright/test'
import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d1e'
const REVIEW_ID = '1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d'
const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const PENDING_ID = '2b3c4d5e-6f7a-4b8c-9d0e-1f2a3b4c5d6e'
const NO_READINGS = { start_date: null, end_date: null, annual_rent: null, start_hijri: null, end_hijri: null }

const ANSWERS: Record<string, unknown> = {
  '/api/health/live': { status: 'ok' },
  '/api/me': {
    display_name: 'مسؤول تجريبي',
    cities: [],
    permissions: ['contract:confirm_terms', 'contract:assign_city'],
  },
  '/api/cities': { items: [RIYADH] },
  '/api/admin/pending': {
    items: [
      {
        id: PENDING_ID,
        contract_number: 'DOC-0001',
        page_count: 3,
        received_at: '2026-12-10',
        suggestion: { city: RIYADH, confidence: 0.8, method: 'label_anchor' },
        number_reading: { value: 'SYN-5003', page: 1, confidence: 0.9 },
      },
    ],
    next_cursor: null,
  },
  [`/api/admin/contracts/${PENDING_ID}/terms`]: {
    contract_number: 'DOC-0001',
    version: 'axeversionaxeversionaxeversion03',
    confirmed: null,
    confirmed_at: null,
    needs_review: false,
    readings: { ...NO_READINGS, start_date: { value: '2025-06-01', page: 1, confidence: 0.9 } },
  },
  '/api/admin/terms': {
    items: [
      { id: ID, contract_number: 'SYN-5001', city: RIYADH, state: 'unconfirmed' },
      { id: REVIEW_ID, contract_number: 'SYN-5002', city: RIYADH, state: 'needs_review' },
    ],
    next_cursor: null,
  },
  [`/api/admin/contracts/${ID}/terms`]: {
    contract_number: 'SYN-5001',
    version: 'axeversionaxeversionaxeversion01',
    showroom: { name: null, suggested: 'معرض تجريبي' },
    confirmed: null,
    confirmed_at: null,
    needs_review: false,
    readings: {
      ...NO_READINGS,
      start_date: { value: '2025-01-01', page: 1, confidence: 0.9 },
      annual_rent: { value: '48000', page: 2, confidence: 0.7 },
    },
  },
  [`/api/admin/contracts/${REVIEW_ID}/terms`]: {
    contract_number: 'SYN-5002',
    version: 'axeversionaxeversionaxeversion02',
    showroom: { name: 'معرض قديم', suggested: 'معرض جديد' },
    confirmed: {
      start_date: '2024-03-01',
      end_date: null,
      annual_rent: 60000,
      start_hijri: null,
      end_hijri: null,
      end_not_stated: true,
      rent_not_stated: false,
    },
    confirmed_at: '2026-11-01T09:00:00Z',
    needs_review: true,
    readings: { ...NO_READINGS, annual_rent: { value: '62000', page: 3, confidence: 0.6 } },
  },
}

// A 1 × 1 gray PNG (synthetic) as every page picture; page 3 has none (404).
const PAGE_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR42mN4DQAA7QDscY0W0wAAAABJRU5ErkJggg=='
const IMAGE = /^\/api\/contracts\/[0-9a-f-]{36}\/pages\/([12])\/image$/

async function mockApi(page: Page): Promise<void> {
  await page.route((url) => url.pathname.startsWith('/api/'), async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    if (IMAGE.test(path)) {
      await route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from(PAGE_PNG, 'base64') })
      return
    }
    const body = ANSWERS[path]
    await (body === undefined ? route.fulfill({ status: 404, json: {} }) : route.fulfill({ json: body }))
  })
}

async function axeIds(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

test('terms queue and editor pass axe (mocked API)', async ({ page }) => {
  await mockApi(page)
  await page.goto('/admin/terms')
  await expect(page.getByRole('table', { name: 'العقود بانتظار تأكيد الشروط' })).toBeVisible()
  expect(await axeIds(page), 'queue').toEqual([])

  await page.getByRole('button', { name: 'مراجعة شروط العقد SYN-5001' }).click()
  await expect(page.getByRole('img', { name: 'صورة الصفحة ١ من العقد' })).toBeVisible()
  await page.getByRole('button', { name: 'تكبير' }).click()
  // A validation error on screen too.
  await page.getByLabel('الأجرة السنوية (ريال)', { exact: true }).fill('')
  await page.getByRole('button', { name: 'تأكيد الشروط' }).click()
  await expect(page.getByText(/أدخل الأجرة السنوية/)).toBeVisible()
  expect(await axeIds(page), 'editor, first confirmation').toEqual([])

  await page.getByRole('button', { name: 'مراجعة شروط العقد SYN-5002' }).click()
  await expect(page.getByText(/يحتاج مراجعة: قراءة أحدث/)).toBeVisible()
  await expect(page.getByLabel(/سبب التعديل/)).toBeVisible()
  // Its reading is on page 3, which has no picture.
  await expect(page.getByText('لا توجد صورة لهذه الصفحة')).toBeVisible()
  expect(await axeIds(page), 'editor, needs review').toEqual([])
})

test('the first confirmation with terms in the city queue passes axe (mocked API)', async ({ page }) => {
  await mockApi(page)
  await page.goto('/admin/pending')
  const row = page.locator('tbody tr').first()
  await row.getByRole('button', { name: 'متابعة إلى الشروط' }).click()
  await expect(page.getByLabel('تاريخ البداية (ميلادي)', { exact: true })).toHaveValue('2025-06-01')
  await expect(page.getByRole('img', { name: 'صورة الصفحة ١ من العقد' })).toBeVisible()
  await page.getByRole('button', { name: 'الصفحة التالية' }).click()
  await expect(page.getByRole('img', { name: 'صورة الصفحة ٢ من العقد' })).toBeVisible()
  await page.getByRole('button', { name: 'تأكيد العقد مع الشروط' }).click()
  await expect(page.getByText(/أدخل تاريخ النهاية/)).toBeVisible()
  expect(await axeIds(page), 'pending terms step').toEqual([])
})
