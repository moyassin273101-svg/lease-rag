// P-23 screens with every API answer stubbed: axe and keyboard-only use of the full contracts
// table, the upload screen (with its target picker), the upload grant on the users screen, and the search on the reader
// list. The shapes are the documented ones (docs/design/frontend-api-needs.md, "Contracts access
// and upload (P-23)"), so these need no backend data; only the end-to-end flow against the real
// API waits for the backend. A request no scenario expects fails the test. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: '22222222-2222-4222-8222-222222222222', code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }
const USER_ID = '33333333-3333-4333-8333-333333333333'
const UPLOAD_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
const REJECTED_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
const TARGET_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'

interface Answer {
  readonly status?: number
  readonly json: unknown
}
type Handler = (request: Request, url: URL) => Answer

/**
 * Answers `/api` by "METHOD path". Anything else under `/api` is recorded and answered 404; the
 * returned list must be empty at the end of the scenario.
 */
async function stubApi(page: Page, me: unknown, handlers: Record<string, Handler>): Promise<string[]> {
  const unexpected: string[] = []
  const all: Record<string, Handler> = {
    'GET /api/health/live': () => ({ json: { status: 'ok' } }),
    'GET /api/me': () => ({ json: me }),
    ...handlers,
  }
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const key = `${request.method()} ${url.pathname}`
      const handler = all[key]
      if (handler === undefined) {
        unexpected.push(key)
        await route.fulfill({ status: 404, json: {} })
        return
      }
      const answer = handler(request, url)
      await route.fulfill({ status: answer.status ?? 200, json: answer.json })
    },
  )
  return unexpected
}

async function axeIds(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

/** What the user typed is sent to the API only: the address of the page never carries it. */
function expectCleanAddress(page: Page): void {
  const url = new URL(page.url())
  expect(url.search, 'the address of the page has no query').toBe('')
  expect(url.hash).toBe('')
}

const reader = (id: string, number: string, showroom: string | null) => ({
  id,
  contract_number: number,
  showroom_name: showroom,
  city: RIYADH,
  status: 'active',
  renewed_by: null,
  renewal_confirmed: false,
  effective_from: '2025-01-01',
  effective_to: '2025-12-31',
  unconfirmed: [],
  archived: false,
})

const CONFIRMED = {
  ...reader('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1', 'SYN-7001', 'معرض تجريبي'),
  start_hijri: '1446-07-01',
  end_hijri: null,
  annual_rent: 48000,
  end_not_stated: false,
  rent_not_stated: false,
  lessee_name: 'مستأجر تجريبي',
  unit_number: 'A-12',
  confirmation: 'confirmed',
  number_confirmed_at: '2026-12-01T08:00:00Z',
  terms_confirmed_at: '2026-12-02T09:30:00Z',
  number_confirmed_by: { id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', display_name: 'مسؤول تجريبي' },
  terms_confirmed_by: { id: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', display_name: 'مسؤول تجريبي' },
  version: 2,
  version_count: 3,
  newer_version_pending: true,
  page_count: 12,
  created_at: '2026-11-20T10:00:00Z',
}

const WAITING = {
  ...CONFIRMED,
  id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2',
  contract_number: 'DOC-7002',
  showroom_name: null,
  city: null,
  effective_to: null,
  unconfirmed: ['effective_from'],
  start_hijri: null,
  annual_rent: null,
  lessee_name: null,
  unit_number: null,
  confirmation: 'pending',
  number_confirmed_at: null,
  terms_confirmed_at: null,
  number_confirmed_by: null,
  terms_confirmed_by: null,
  version: 0,
  version_count: 1,
  newer_version_pending: false,
  page_count: 0,
}

const REVIEW = {
  ...CONFIRMED,
  id: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3',
  contract_number: 'SYN-7003',
  effective_to: null,
  end_not_stated: true,
  annual_rent: null,
  rent_not_stated: true,
  confirmation: 'needs_review',
  newer_version_pending: false,
  archived: true,
}

test('the full contracts table: axe, and filters and details by keyboard (stubbed API)', async ({ page }) => {
  const asked: URL[] = []
  const unexpected = await stubApi(
    page,
    {
      display_name: 'مسؤول تجريبي',
      cities: [],
      permissions: ['contract:read_details', 'contract:assign_city', 'contract:confirm_terms'],
    },
    {
      'GET /api/cities': () => ({ json: { items: [RIYADH, JEDDAH] } }),
      'GET /api/admin/contracts': (_request, url) => {
        const q = url.searchParams.get('q')
        if (url.searchParams.get('view') !== 'current') {
          return { json: { items: [], next_cursor: null, total: 0 } }
        }
        asked.push(url)
        const items = q === null ? [CONFIRMED, WAITING, REVIEW] : q === 'SYN-7003' ? [REVIEW] : []
        return { json: { items, next_cursor: null, total: items.length } }
      },
    },
  )
  await page.goto('/admin/contracts')
  const table = page.getByRole('table', { name: 'كل العقود بتفاصيلها' })
  await expect(table.getByRole('row')).toHaveCount(4)
  expect(await axeIds(page), 'table').toEqual([])

  // Details open with the keyboard, and the opened row passes too.
  const details = page.getByLabel('تفاصيل العقد SYN-7001')
  await details.focus()
  await page.keyboard.press('Enter')
  await expect(page.locator('details[open]')).toHaveCount(1)
  await expect(page.locator('details[open]').getByText('مستأجر تجريبي').first()).toBeVisible()
  expect(await axeIds(page), 'details open').toEqual([])

  // Filters by keyboard only: type, move through the selects, apply with Enter.
  const form = page.getByRole('form', { name: 'ترشيح العقود وترتيبها' })
  const search = form.getByLabel('رقم العقد أو اسم المعرض')
  await search.focus()
  await page.keyboard.type('SYN-7003')
  // Each label wraps its select, so the selects are taken in the order of the form: city, status,
  // confirmation, sort key, direction.
  const selects = form.getByRole('combobox')
  await expect(selects).toHaveCount(5)
  for (let index = 0; index < 5; index += 1) {
    await page.keyboard.press('Tab')
    await expect(selects.nth(index)).toBeFocused()
  }
  await page.keyboard.press('Tab')
  await expect(form.getByRole('checkbox', { name: 'تاريخ النهاية غير معروف فقط' })).toBeFocused()
  await page.keyboard.press('Tab')
  await expect(form.getByRole('button', { name: 'تطبيق' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(table.getByRole('row')).toHaveCount(2)
  await expect(page.getByText('عدد العقود المطابقة: ١، المعروض منها: ١')).toBeVisible()
  expect(asked.at(-1)?.searchParams.get('q')).toBe('SYN-7003')
  expectCleanAddress(page)
  // The link to the terms carries a contract ID, never what was typed.
  await expect(page.getByRole('link', { name: 'تأكيد أو تصحيح الشروط للعقد SYN-7003' })).toHaveAttribute(
    'href',
    `/admin/terms?contract=${REVIEW.id}`,
  )
  expect(await axeIds(page), 'filtered').toEqual([])

  // No match: the empty state.
  await search.focus()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type('لا شيء')
  await page.keyboard.press('Enter')
  await expect(page.getByText('لا توجد عقود مطابقة.')).toBeVisible()
  expectCleanAddress(page)
  expect(await axeIds(page), 'no match').toEqual([])
  expect(unexpected).toEqual([])
})

const upload = (change: Record<string, unknown> = {}) => ({
  id: UPLOAD_ID,
  kind: 'version',
  city: RIYADH,
  state: 'queued',
  reason_code: null,
  showroom_suggested: 'معرض تجريبي',
  created_at: '2026-12-27T09:00:00Z',
  target_contract_number: 'SYN-8001',
  contract_id: null,
  ...change,
})

const REJECTED = upload({
  id: REJECTED_ID,
  kind: 'new',
  state: 'rejected',
  reason_code: 'encrypted',
  target_contract_number: null,
  created_at: '2026-12-26T09:00:00Z',
})

test('the upload screen: axe, and a new version uploaded by keyboard (stubbed API)', async ({ page }) => {
  let posts = 0
  const targetSearches: URL[] = []
  const unexpected = await stubApi(
    page,
    { display_name: 'رافع تجريبي', cities: [RIYADH], permissions: ['contract:read', 'contract:upload'] },
    {
      'GET /api/uploads': () => {
        // After the upload the first poll finds it processed, so polling ends.
        const items =
          posts === 0 ? [REJECTED] : [upload({ state: 'awaiting_confirmation', contract_id: TARGET_ID }), REJECTED]
        return { json: { items, next_cursor: null } }
      },
      'GET /api/contracts': (_request, url) => {
        targetSearches.push(url)
        return { json: { items: [reader(TARGET_ID, 'SYN-8001', 'معرض الهدف')], next_cursor: null } }
      },
      'POST /api/uploads': () => {
        posts += 1
        return { status: 202, json: upload() }
      },
    },
  )
  await page.goto('/uploads')
  const form = page.getByRole('form', { name: 'رفع عقد' })
  const list = page.getByRole('table', { name: 'ملفاتي المرفوعة' })
  await expect(list.getByText('الملف محمي بكلمة مرور. ارفع نسخة غير محمية.')).toBeVisible()
  expect(await axeIds(page), 'form and list').toEqual([])

  // Sending with nothing chosen: a message, no request.
  await form.getByRole('button', { name: 'رفع الملف' }).focus()
  await page.keyboard.press('Enter')
  await expect(form.getByRole('alert')).toHaveText('اختر ملف PDF.')
  expect(await axeIds(page), 'form with a problem').toEqual([])

  // The kind by arrow keys; the target by a search that Enter starts without sending the form.
  await form.getByRole('radio', { name: 'عقد جديد' }).focus()
  await page.keyboard.press('ArrowDown')
  await expect(form.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' })).toBeChecked()
  const target = form.getByRole('group', { name: 'العقد المستهدف' })
  await target.getByLabel('رقم العقد أو اسم المعرض').focus()
  await page.keyboard.type('SYN-8')
  await page.keyboard.press('Enter')
  const choice = target.getByRole('radio', { name: /SYN-8001/ })
  await expect(choice).toBeVisible()
  expect(posts).toBe(0)
  expect(targetSearches.at(-1)?.searchParams.get('q')).toBe('SYN-8')
  expect(targetSearches.at(-1)?.searchParams.get('scope')).toBe('upload_target')
  expectCleanAddress(page)
  await choice.focus()
  await page.keyboard.press('Space')
  await expect(choice).toBeChecked()
  expect(await axeIds(page), 'target chosen').toEqual([])

  // A synthetic file: the header of a PDF ("%PDF-1.7") and nothing else.
  await form.getByLabel(/ملف العقد/).setInputFiles({
    name: 'معرض تجريبي.pdf',
    mimeType: 'application/pdf',
    buffer: Buffer.from('JVBERi0xLjcK', 'base64'),
  })
  await form.getByRole('button', { name: 'رفع الملف' }).focus()
  await page.keyboard.press('Enter')
  await expect(form.getByText('استُلم الملف وهو في الانتظار. تظهر حالته في القائمة أدناه.')).toBeVisible()
  expect(posts).toBe(1)
  // The moving item is polled until the server reports it processed.
  await expect(list.getByText('بانتظار التأكيد')).toBeVisible({ timeout: 10_000 })
  await expect(list.getByRole('link', { name: 'فتح العقد' })).toHaveAttribute('href', `/contracts/${TARGET_ID}`)
  expect(await axeIds(page), 'after the upload').toEqual([])
  expectCleanAddress(page)
  expect(unexpected).toEqual([])
})

test('the target picker: a renewed contract is a target for a version only (stubbed API)', async ({ page }) => {
  const RENEWED_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd2'
  const unexpected = await stubApi(
    page,
    { display_name: 'رافع تجريبي', cities: [RIYADH], permissions: ['contract:read', 'contract:upload'] },
    {
      'GET /api/uploads': () => ({ json: { items: [], next_cursor: null } }),
      'GET /api/contracts': () => ({
        json: {
          items: [
            reader(TARGET_ID, 'SYN-8001', 'معرض الهدف'),
            { ...reader(RENEWED_ID, 'SYN-8002', 'معرض مجدد'), status: 'renewed' },
          ],
          next_cursor: null,
        },
      }),
    },
  )
  await page.goto('/uploads')
  const form = page.getByRole('form', { name: 'رفع عقد' })
  await form.getByRole('radio', { name: 'عقد جديد' }).focus()
  await page.keyboard.press('ArrowDown')
  await expect(form.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' })).toBeChecked()
  const target = form.getByRole('group', { name: 'العقد المستهدف' })
  await target.getByLabel('رقم العقد أو اسم المعرض').focus()
  await page.keyboard.type('SYN-8')
  await page.keyboard.press('Enter')

  // For a new version it can be chosen and carries no mark.
  const renewed = target.getByRole('radio', { name: /SYN-8002/ })
  await expect(renewed).toBeEnabled()
  await expect(target.getByText('مجدد من قبل')).toHaveCount(0)
  await renewed.focus()
  await page.keyboard.press('Space')
  await expect(renewed).toBeChecked()

  // As a renewal: the choice is cleared, the contract is marked and cannot be chosen.
  await form.getByRole('radio', { name: 'نسخة جديدة لعقد موجود' }).focus()
  await page.keyboard.press('ArrowDown')
  await expect(form.getByRole('radio', { name: 'تجديد لعقد موجود' })).toBeChecked()
  await expect(renewed).not.toBeChecked()
  await expect(renewed).toBeDisabled()
  await expect(target.getByText('مجدد من قبل')).toHaveCount(1)
  await expect(target.getByRole('radio', { name: /SYN-8001/ })).toBeEnabled()
  expect(await axeIds(page), 'a renewal: a renewed contract cannot be chosen').toEqual([])
  expect(unexpected).toEqual([])
})

test('the upload grant on the users screen: axe and keyboard (stubbed API)', async ({ page }) => {
  let canUpload = false
  const bodies: unknown[] = []
  const user = () => ({
    id: USER_ID,
    display_name: 'قارئ تجريبي',
    is_active: true,
    cities: [RIYADH],
    roles: canUpload ? ['city_reader', 'contract_uploader'] : ['city_reader'],
    can_upload: canUpload,
  })
  const unexpected = await stubApi(
    page,
    { display_name: 'مسؤول تجريبي', cities: [], permissions: ['user:manage', 'contract:upload'] },
    {
      'GET /api/admin/users': () => ({ json: { items: [user()] } }),
      [`PATCH /api/admin/users/${USER_ID}`]: (request) => {
        const body = request.postDataJSON() as { can_upload: boolean }
        bodies.push(body)
        canUpload = body.can_upload
        return { json: user() }
      },
    },
  )
  await page.goto('/admin/users')
  const grant = page.getByRole('button', { name: 'منح صلاحية الرفع للمستخدم قارئ تجريبي' })
  await expect(grant).toBeVisible()
  expect(await axeIds(page), 'users, no grant').toEqual([])

  await grant.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText('مُنح قارئ تجريبي صلاحية رفع العقود.')).toBeFocused()
  await expect(page.getByText('يرفع العقود', { exact: true })).toBeVisible()
  expect(await axeIds(page), 'users, granted').toEqual([])

  // Taking it away asks first; nothing is sent until the step is confirmed.
  await page.getByRole('button', { name: 'سحب صلاحية الرفع من قارئ تجريبي' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText(/سحب صلاحية رفع العقود من قارئ تجريبي؟/)).toBeVisible()
  expect(bodies).toEqual([{ can_upload: true }])
  expect(await axeIds(page), 'users, confirmation step').toEqual([])
  await page.getByRole('button', { name: 'تأكيد السحب' }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText('سُحبت صلاحية رفع العقود من قارئ تجريبي.')).toBeFocused()
  expect(bodies).toEqual([{ can_upload: true }, { can_upload: false }])
  expect(unexpected).toEqual([])
})

test('the search on the reader list: axe and keyboard, and the address stays clean (stubbed API)', async ({
  page,
}) => {
  const asked: URL[] = []
  const FIRST = reader('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1', 'SYN-9001', 'معرض النخيل التجريبي')
  const SECOND = reader('eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2', 'SYN-9002', null)
  const unexpected = await stubApi(
    page,
    { display_name: 'قارئ تجريبي', cities: [RIYADH], permissions: ['contract:read'] },
    {
      'GET /api/contracts': (_request, url) => {
        const q = url.searchParams.get('q')
        if (url.searchParams.get('view') !== 'current') {
          return { json: { items: [], next_cursor: null, total: 0 } }
        }
        asked.push(url)
        const items = q === null ? [FIRST, SECOND] : q === 'النخيل' ? [FIRST] : []
        return { json: { items, next_cursor: null } }
      },
    },
  )
  await page.goto('/contracts')
  await expect(page.getByText('SYN-9002')).toBeVisible()
  expect(await axeIds(page), 'list with the search field').toEqual([])

  const search = page.getByRole('search').getByLabel('رقم العقد أو اسم المعرض')
  await search.focus()
  await page.keyboard.type('النخيل')
  await page.keyboard.press('Enter')
  await expect(page.getByText('SYN-9002')).toHaveCount(0)
  await expect(page.getByText('SYN-9001')).toBeVisible()
  expect(asked.at(-1)?.searchParams.get('q')).toBe('النخيل')
  expectCleanAddress(page)
  expect(await axeIds(page), 'search results').toEqual([])

  await search.focus()
  await page.keyboard.press('ControlOrMeta+a')
  await page.keyboard.type('zzz')
  await page.keyboard.press('Tab')
  await expect(page.getByRole('button', { name: 'بحث في القائمة' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByText('لا توجد عقود مطابقة.')).toBeVisible()
  expectCleanAddress(page)
  expect(await axeIds(page), 'no match').toEqual([])
  expect(unexpected).toEqual([])
})
