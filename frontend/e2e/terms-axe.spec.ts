// Contract terms screen (P-21): axe on the queue and on the editor with the page beside the
// values, every API answer mocked (the documented shapes of docs/design/frontend-api-needs.md,
// "Contract terms"). Needs no backend data. The end-to-end flow against the real API follows once
// the backend PR is merged. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page, Route } from '@playwright/test'
import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const ID = '0f1e2d3c-4b5a-4968-8778-695a4b3c2d1e'
const REVIEW_ID = '1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d'
const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const NO_READINGS = { start_date: null, end_date: null, annual_rent: null, start_hijri: null, end_hijri: null }

const ANSWERS: Record<string, unknown> = {
  '/api/health/live': { status: 'ok' },
  '/api/me': { display_name: 'مسؤول تجريبي', cities: [], permissions: ['contract:confirm_terms'] },
  '/api/admin/terms': {
    items: [
      { id: ID, contract_number: 'SYN-5001', city: RIYADH, state: 'unconfirmed' },
      { id: REVIEW_ID, contract_number: 'SYN-5002', city: RIYADH, state: 'needs_review' },
    ],
    next_cursor: null,
  },
  [`/api/admin/contracts/${ID}/terms`]: {
    contract_number: 'SYN-5001',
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

async function mockApi(page: Page): Promise<void> {
  await page.route((url) => url.pathname.startsWith('/api/'), async (route: Route) => {
    const path = new URL(route.request().url()).pathname
    const pageMatch = /^\/api\/contracts\/[0-9a-f-]{36}\/pages\/(\d+)$/.exec(path)
    if (pageMatch !== null) {
      const n = Number(pageMatch[1])
      await route.fulfill({ json: { contract_number: 'SYN', page_number: n, text: `نص تجريبي للصفحة ${String(n)}` } })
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
  await expect(page.getByText('نص تجريبي للصفحة 1')).toBeVisible()
  // A validation error on screen too.
  await page.getByLabel('الأجرة السنوية (ريال)').fill('')
  await page.getByRole('button', { name: 'تأكيد الشروط' }).click()
  await expect(page.getByText(/أدخل الأجرة السنوية/)).toBeVisible()
  expect(await axeIds(page), 'editor, first confirmation').toEqual([])

  await page.getByRole('button', { name: 'مراجعة شروط العقد SYN-5002' }).click()
  await expect(page.getByRole('note')).toContainText('يحتاج مراجعة')
  await expect(page.getByLabel(/سبب التعديل/)).toBeVisible()
  expect(await axeIds(page), 'editor, needs review').toEqual([])
})
