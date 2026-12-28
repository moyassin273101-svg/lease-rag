// The administrator's decision on uploads (P-23) with every API answer stubbed: axe and
// keyboard-only use of the uploads screen (a version: compare, accept, 409, reject with its
// confirmation step; a renewal: the pages of its uploaded document) and of the confirmation,
// which reads the upload by its ID and prefills from the server's answer. The
// shapes are the documented ones (docs/design/frontend-api-needs.md, "Deciding an upload"), so
// these need no backend; the end-to-end flow against the real API waits for the backend. A
// request no scenario expects fails the test. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page, Request } from '@playwright/test'
import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']

const RIYADH = { id: '11111111-1111-4111-8111-111111111111', code: 'RIYADH', name: 'Riyadh', name_ar: 'الرياض' }
const JEDDAH = { id: '22222222-2222-4222-8222-222222222222', code: 'JEDDAH', name: 'Jeddah', name_ar: 'جدة' }
const FIRST_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc1'
const SECOND_ID = 'cccccccc-cccc-4ccc-8ccc-ccccccccccc2'
const TARGET_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd1'
const OTHER_TARGET_ID = 'dddddddd-dddd-4ddd-8ddd-ddddddddddd2'
const WAITING_CONTRACT_ID = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1'
const OTHER_WAITING_ID = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee2'

const ADMIN = {
  display_name: 'مسؤول تجريبي',
  cities: [],
  permissions: ['contract:read', 'contract:read_all', 'contract:assign_city'],
}

// A 1 × 1 gray PNG (synthetic) as every page picture.
const PAGE_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR42mN4DQAA7QDscY0W0wAAAABJRU5ErkJggg=='

type Answer = { readonly status?: number; readonly json: unknown } | { readonly png: true }
type Handler = (request: Request, url: URL) => Answer

/**
 * Answers `/api` by "METHOD path". Anything else under `/api` is recorded and answered 404; the
 * returned list must be empty at the end of the scenario. `asked` holds every request, in order.
 */
async function stubApi(
  page: Page,
  handlers: Record<string, Handler>,
): Promise<{ unexpected: string[]; asked: string[] }> {
  const unexpected: string[] = []
  const asked: string[] = []
  const all: Record<string, Handler> = {
    'GET /api/health/live': () => ({ json: { status: 'ok' } }),
    'GET /api/me': () => ({ json: ADMIN }),
    ...handlers,
  }
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const key = `${request.method()} ${url.pathname}`
      asked.push(key)
      const handler = all[key]
      if (handler === undefined) {
        unexpected.push(key)
        await route.fulfill({ status: 404, json: {} })
        return
      }
      const answer = handler(request, url)
      if ('png' in answer) {
        await route.fulfill({ status: 200, contentType: 'image/png', body: Buffer.from(PAGE_PNG, 'base64') })
      } else if (answer.status === 204) {
        await route.fulfill({ status: 204 })
      } else {
        await route.fulfill({ status: answer.status ?? 200, json: answer.json })
      }
    },
  )
  return { unexpected, asked }
}

async function axeIds(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

const upload = (change: Record<string, unknown> = {}) => ({
  id: FIRST_ID,
  kind: 'version',
  state: 'awaiting_confirmation',
  reason_code: null,
  created_at: '2026-12-27T09:00:00Z',
  uploader: { id: '33333333-3333-4333-8333-333333333333', display_name: 'رافع تجريبي' },
  city: RIYADH,
  showroom_suggested: 'معرض تجريبي',
  target: { contract_id: TARGET_ID, contract_number: 'SYN-8001', city: RIYADH },
  contract_id: TARGET_ID,
  document: { version: 3, page_count: 3, has_page_images: true },
  current_version: 2,
  decision: null,
  ...change,
})

const reading = (value: string, page: number) => ({ value, page, confidence: 0.9 })

const versionKeys = {
  readings: {
    start_date: reading('2025-01-01', 1),
    end_date: reading('2026-12-31', 1),
    annual_rent: reading('52000', 2),
    start_hijri: null,
    end_hijri: null,
  },
  confirmed: {
    start_date: '2025-01-01',
    end_date: '2025-12-31',
    annual_rent: 48000,
    start_hijri: null,
    end_hijri: null,
    end_not_stated: false,
    rent_not_stated: false,
  },
  showroom: { name: 'معرض الهدف', suggested: 'معرض تجريبي' },
}

const ACCEPT_LABEL = 'قبول النسخة واعتمادها نسخة حالية'

test('deciding an uploaded version: axe, and accept, 409 and reject by keyboard (stubbed API)', async ({ page }) => {
  const second = {
    id: SECOND_ID,
    target: { contract_id: OTHER_TARGET_ID, contract_number: 'SYN-8002', city: RIYADH },
    contract_id: OTHER_TARGET_ID,
  }
  const decided = new Set<string>()
  // The second upload's contract gets another current version while the administrator looks at it.
  let secondCurrent = 2
  const bodies: Record<string, unknown[]> = { accept: [], reject: [] }
  const items = () =>
    [upload(), upload({ ...second, current_version: secondCurrent })].filter((item) => !decided.has(item.id))
  const { unexpected, asked } = await stubApi(page, {
    'GET /api/admin/uploads': () => ({ json: { items: items(), next_cursor: null } }),
    [`GET /api/admin/uploads/${FIRST_ID}`]: () => ({ json: { ...upload(), ...versionKeys } }),
    [`GET /api/admin/uploads/${SECOND_ID}`]: () => ({
      json: { ...upload({ ...second, current_version: secondCurrent }), ...versionKeys },
    }),
    [`GET /api/admin/uploads/${FIRST_ID}/pages/1/image`]: () => ({ png: true }),
    [`GET /api/admin/uploads/${FIRST_ID}/pages/2/image`]: () => ({ png: true }),
    [`GET /api/admin/uploads/${SECOND_ID}/pages/1/image`]: () => ({ png: true }),
    [`POST /api/admin/uploads/${FIRST_ID}/accept`]: (request) => {
      bodies['accept']?.push(request.postDataJSON())
      decided.add(FIRST_ID)
      return { status: 204, json: null }
    },
    [`POST /api/admin/uploads/${SECOND_ID}/accept`]: (request) => {
      bodies['accept']?.push(request.postDataJSON())
      secondCurrent = 3
      return { status: 409, json: { error: { code: 'conflict', message: 'm' } } }
    },
    [`POST /api/admin/uploads/${SECOND_ID}/reject`]: (request) => {
      bodies['reject']?.push(request.postDataJSON())
      decided.add(SECOND_ID)
      return { status: 204, json: null }
    },
  })

  await page.goto('/admin/uploads')
  const table = page.getByRole('table', { name: 'الملفات المرفوعة والقرار فيها' })
  await expect(table.getByText('SYN-8002')).toBeVisible()
  await expect(page.getByRole('link', { name: 'الملفات المرفوعة' })).toHaveAttribute('aria-current', 'page')
  expect(await axeIds(page), 'the waiting uploads').toEqual([])
  // The single item is read only when an upload is opened.
  expect(asked.filter((key) => key.startsWith('GET /api/admin/uploads/'))).toEqual([])

  // Open the first upload: focus moves to the panel's heading.
  await page.getByRole('button', { name: /^فتح للقرار: الملف ١،/ }).focus()
  await page.keyboard.press('Enter')
  const panel = page.getByRole('region', { name: /القرار في ملف مرفوع/ })
  await expect(panel.getByRole('heading', { name: /القرار في ملف مرفوع: نسخة جديدة/ })).toBeFocused()
  await expect(panel.getByRole('img', { name: 'صورة الصفحة ١ من المستند المرفوع' })).toBeVisible()
  await expect(panel.getByText('يختلف عن المؤكد')).toHaveCount(2)
  expect(await axeIds(page), 'a version beside the confirmed values').toEqual([])

  // The page of a value, from the upload's own image route.
  await panel.getByRole('button', { name: /^اعرض الصفحة ٢ لقيمة الأجرة/ }).focus()
  await page.keyboard.press('Enter')
  await expect(panel.getByRole('img', { name: 'صورة الصفحة ٢ من المستند المرفوع' })).toBeVisible()
  expect(asked.some((key) => key.startsWith('GET /api/contracts/'))).toBe(false)

  // Accept: the outcome takes focus and the list is read again.
  await panel.getByRole('button', { name: ACCEPT_LABEL }).focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText('قُبلت النسخة ٣ للعقد SYN-8001 وصارت النسخة الحالية.')).toBeFocused()
  await expect(table.getByText('SYN-8001')).toHaveCount(0)
  expect(bodies['accept']).toEqual([{ current_version: 2 }])
  expect(await axeIds(page), 'after an accept').toEqual([])

  // The second: the accept meets a 409. The item is loaded again and nothing is resent.
  await page.getByRole('button', { name: /^فتح للقرار: الملف ١،/ }).focus()
  await page.keyboard.press('Enter')
  await panel.getByRole('button', { name: ACCEPT_LABEL }).focus()
  // (The dev server's StrictMode mounts twice, so the reads so far are counted, not assumed.)
  const reads = () => asked.filter((key) => key === `GET /api/admin/uploads/${SECOND_ID}`).length
  const readsBefore = reads()
  await page.keyboard.press('Enter')
  await expect(panel.getByRole('alert')).toContainText('تغيّرت حالة هذا الملف منذ فتحه')
  await expect(panel.getByText(/النسخة الحالية للعقد: ٣/)).toBeVisible()
  await expect(panel.getByRole('button', { name: ACCEPT_LABEL })).toHaveCount(0)
  await expect(panel.getByText(/يمكن رفضها فقط/)).toBeVisible()
  expect(bodies['accept']).toEqual([{ current_version: 2 }, { current_version: 2 }])
  expect(reads()).toBe(readsBefore + 1)
  expect(asked.filter((key) => key === `POST /api/admin/uploads/${SECOND_ID}/accept`)).toHaveLength(1)
  expect(await axeIds(page), 'after a 409: reject only').toEqual([])

  // Reject: the reason by keyboard, then a confirmation step; nothing is sent before it.
  const reason = panel.getByLabel('سبب الرفض')
  await expect(reason).toHaveValue('superseded')
  await reason.focus()
  await page.keyboard.press('ArrowDown')
  await expect(reason).toHaveValue('other')
  await page.keyboard.press('ArrowUp')
  await expect(reason).toHaveValue('superseded')
  await page.keyboard.press('Tab')
  await expect(panel.getByRole('button', { name: 'رفض الملف' })).toBeFocused()
  await page.keyboard.press('Enter')
  const step = panel.getByRole('alertdialog')
  await expect(step).toContainText('رفض هذا الملف بسبب «اعتُمدت نسخة أحدث»؟')
  await expect(step.getByRole('button', { name: 'تأكيد الرفض' })).toBeFocused()
  expect(bodies['reject']).toEqual([])
  expect(await axeIds(page), 'the confirmation step of a reject').toEqual([])

  // Escape leaves the step without sending; the second time it is confirmed.
  await page.keyboard.press('Escape')
  await expect(step).toHaveCount(0)
  expect(bodies['reject']).toEqual([])
  await panel.getByRole('button', { name: 'رفض الملف' }).focus()
  await page.keyboard.press('Enter')
  await expect(step.getByRole('button', { name: 'تأكيد الرفض' })).toBeFocused()
  await page.keyboard.press('Enter')
  await expect(page.getByText(/^رُفض الملف\./)).toBeFocused()
  await expect(page.getByText('لا توجد ملفات بانتظار القرار.')).toBeVisible()
  expect(bodies['reject']).toEqual([{ reason: 'superseded' }])
  expect(await axeIds(page), 'nothing waits').toEqual([])
  expect(unexpected).toEqual([])
})

test('a renewal goes to the confirmation, prefilled: axe and keyboard (stubbed API)', async ({ page }) => {
  const renewal = upload({
    kind: 'renewal',
    city: JEDDAH,
    target: { contract_id: TARGET_ID, contract_number: 'SYN-8001', city: JEDDAH },
    contract_id: WAITING_CONTRACT_ID,
    current_version: null,
  })
  const pending = (id: string, number: string) => ({
    id,
    contract_number: number,
    page_count: 2,
    received_at: '2026-12-27',
    suggestion: { city: RIYADH, confidence: 0.82, method: 'label_anchor' },
    number_reading: { value: 'SYN-9101', page: 1, confidence: 0.9 },
  })
  const confirms: unknown[] = []
  const { unexpected, asked } = await stubApi(page, {
    'GET /api/admin/uploads': () => ({ json: { items: [renewal], next_cursor: null } }),
    [`GET /api/admin/uploads/${FIRST_ID}`]: () => ({ json: renewal }),
    [`GET /api/admin/uploads/${FIRST_ID}/pages/1/image`]: () => ({ png: true }),
    [`GET /api/admin/uploads/${FIRST_ID}/pages/2/image`]: () => ({ png: true }),
    'GET /api/admin/pending': () => ({
      json: {
        items: [pending(OTHER_WAITING_ID, 'DOC-9002'), pending(WAITING_CONTRACT_ID, 'DOC-9001')],
        next_cursor: null,
      },
    }),
    'GET /api/cities': () => ({ json: { items: [RIYADH, JEDDAH] } }),
    [`GET /api/admin/contracts/${WAITING_CONTRACT_ID}/terms`]: () => ({
      json: {
        contract_number: 'DOC-9001',
        confirmed: null,
        confirmed_at: null,
        needs_review: false,
        readings: versionKeys.readings,
        version: 'pendingversionpendingversion0001',
      },
    }),
    [`GET /api/contracts/${WAITING_CONTRACT_ID}/pages/1/image`]: () => ({ png: true }),
    [`POST /api/admin/pending/${WAITING_CONTRACT_ID}/confirm`]: (request) => {
      confirms.push(request.postDataJSON())
      return { status: 204, json: null }
    },
  })

  await page.goto('/admin/uploads')
  await page.getByRole('button', { name: /^فتح للقرار: الملف ١، تجديد/ }).focus()
  await page.keyboard.press('Enter')
  const panel = page.getByRole('region', { name: /القرار في ملف مرفوع/ })
  await expect(panel.getByRole('button', { name: ACCEPT_LABEL })).toHaveCount(0)
  await expect(panel.getByRole('button', { name: 'رفض الملف' })).toBeVisible()
  // The uploaded document is there to look at before a reject: only the page shown is asked for.
  await expect(panel.getByRole('img', { name: 'صورة الصفحة ١ من المستند المرفوع' })).toBeVisible()
  expect(await axeIds(page), 'a renewal: its document, link and reject').toEqual([])
  const pictures = () => [...new Set(asked.filter((key) => key.includes('/pages/')))]
  expect(pictures()).toEqual([`GET /api/admin/uploads/${FIRST_ID}/pages/1/image`])
  await panel.getByRole('button', { name: 'الصفحة التالية' }).focus()
  await page.keyboard.press('Enter')
  await expect(panel.getByRole('img', { name: 'صورة الصفحة ٢ من المستند المرفوع' })).toBeVisible()
  expect(pictures()).toEqual([
    `GET /api/admin/uploads/${FIRST_ID}/pages/1/image`,
    `GET /api/admin/uploads/${FIRST_ID}/pages/2/image`,
  ])
  // Shown from the list: the single item is not read on this screen.
  expect(asked).not.toContain(`GET /api/admin/uploads/${FIRST_ID}`)

  await panel.getByRole('link', { name: 'متابعة إلى تأكيد العقد' }).focus()
  await page.keyboard.press('Enter')
  // The address names the upload and nothing else; the rest is the server's answer.
  await expect(page).toHaveURL(new RegExp(`/admin/pending\\?upload=${FIRST_ID}$`))

  // The contract of the upload comes first, with what the uploader chose.
  const row = page.getByRole('row').nth(1)
  await expect(row).toContainText('DOC-9001')
  expect(asked).toContain(`GET /api/admin/uploads/${FIRST_ID}`)
  await expect(row.getByRole('note')).toContainText('المدينة والعقد المجدَّد معبآن مما اختاره الرافع.')
  await expect(row.getByLabel('المدينة')).toHaveValue(JEDDAH.id)
  const renews = row.getByLabel(/يجدد عقد رقم/)
  await expect(renews).toHaveValue(TARGET_ID)
  // The number of the contract to renew, not only its ID.
  await expect(renews).toHaveAccessibleDescription(/العقد الذي اختاره الرافع للتجديد: رقم SYN-8001/)
  // Both stay changeable, by keyboard.
  await row.getByLabel('المدينة').focus()
  await page.keyboard.press('ArrowUp')
  await expect(row.getByLabel('المدينة')).toHaveValue(RIYADH.id)
  await page.keyboard.press('ArrowDown')
  await expect(row.getByLabel('المدينة')).toHaveValue(JEDDAH.id)
  expect(await axeIds(page), 'the prefilled confirmation').toEqual([])

  await row.getByRole('button', { name: 'متابعة إلى الشروط' }).focus()
  await page.keyboard.press('Enter')
  const confirm = page.getByRole('button', { name: 'تأكيد العقد مع الشروط' })
  await expect(confirm).toBeVisible()
  expect(await axeIds(page), 'the terms step').toEqual([])
  await confirm.focus()
  await page.keyboard.press('Enter')
  await expect(page.getByText(/تم تأكيد العقد/)).toBeFocused()
  expect(confirms).toHaveLength(1)
  expect(confirms[0]).toMatchObject({
    city_id: JEDDAH.id,
    contract_number: 'SYN-9101',
    renews_contract_id: TARGET_ID,
  })
  // Decided: the address no longer names the upload.
  expect(new URL(page.url()).search).toBe('')
  expect(unexpected).toEqual([])
})

test('an upload that is gone or no longer waits prefills nothing: axe (stubbed API)', async ({ page }) => {
  const pendingItem = {
    id: WAITING_CONTRACT_ID,
    contract_number: 'DOC-9001',
    page_count: 2,
    received_at: '2026-12-27',
    suggestion: { city: RIYADH, confidence: 0.82, method: 'label_anchor' },
    number_reading: null,
  }
  const decided = upload({
    id: SECOND_ID,
    kind: 'renewal',
    state: 'rejected',
    reason_code: 'rejected_by_admin',
    city: JEDDAH,
    contract_id: WAITING_CONTRACT_ID,
    current_version: null,
  })
  const { unexpected } = await stubApi(page, {
    'GET /api/admin/pending': () => ({ json: { items: [pendingItem], next_cursor: null } }),
    'GET /api/cities': () => ({ json: { items: [RIYADH, JEDDAH] } }),
    [`GET /api/admin/uploads/${FIRST_ID}`]: () => ({ status: 404, json: { error: { code: 'not_found', message: 'm' } } }),
    [`GET /api/admin/uploads/${SECOND_ID}`]: () => ({ json: decided }),
  })

  await page.goto(`/admin/pending?upload=${FIRST_ID}`)
  const row = page.getByRole('row').nth(1)
  await expect(row).toContainText('DOC-9001')
  await expect(page.getByText('الملف المرفوع غير موجود أو لم يعد متاحًا. لم يُعبأ شيء منه.')).toBeVisible()
  // The system's suggestion, as without an upload, and no claim about an uploader.
  await expect(row.getByLabel('المدينة')).toHaveValue(RIYADH.id)
  await expect(row.getByLabel(/يجدد عقد رقم/)).toHaveValue('')
  await expect(page.getByText(/مما اختاره الرافع/)).toHaveCount(0)
  expect(await axeIds(page), 'an upload that is gone').toEqual([])

  await page.goto(`/admin/pending?upload=${SECOND_ID}`)
  await expect(page.getByRole('row').nth(1)).toContainText('DOC-9001')
  await expect(page.getByText('هذا الملف المرفوع لا ينتظر تأكيدًا الآن. لم يُعبأ شيء منه.')).toBeVisible()
  await expect(page.getByRole('row').nth(1).getByLabel('المدينة')).toHaveValue(RIYADH.id)
  await expect(page.getByText(/مما اختاره الرافع/)).toHaveCount(0)
  expect(await axeIds(page), 'an upload that no longer waits').toEqual([])
  expect(unexpected).toEqual([])
})
