// P-23, the whole upload flow against the real API and the real ingestion services (mover,
// sandboxes, loader; scan off): a city user uploads, the administrator decides, and each side
// sees what it may. Needs more than the other specs (e2e/README.md, "Uploads end to end"):
//
//   E2E_UPLOADS=1            the stack runs the `ingest` profile with LEASE_UPLOAD_SCAN=off
//   E2E_UPLOAD_PDFS=<dir>    syn-001-text.pdf … syn-004-text.pdf, synthetic, generated outside the
//                            repository (python -m lease_rag.dev.synthetic --count 4 --scanned-every 0)
//
// Without both it is skipped. It changes the stack (a seeded contract gets a new version, two
// contracts are created, one seeded contract becomes renewed, user A holds the right to upload
// while it runs): a disposable stack only. Synthetic data only; no file is committed.
// Named to run last: it changes seeded contracts that other specs read as the seed left them.
import type { APIResponse, Browser, BrowserContext, Page } from '@playwright/test'
import { displayNameOf, expect, guardContext, me, signIn, test, userFrom } from './support'

const NAV = 'التنقل الرئيسي'
const NO_ACCESS = 'لا تملك صلاحية عرض هذه الصفحة'
const RUN = Date.now().toString(36).toUpperCase()
// One file passes the mover, three sandboxes and the loader (OCR is not needed for these files).
const PIPELINE_MS = 240_000

const enabled = process.env['E2E_UPLOADS'] === '1'
const pdfDir = process.env['E2E_UPLOAD_PDFS'] ?? ''

/** The four files the generator writes; a missing one fails the upload that needs it. */
function pdfs(): string[] {
  return [1, 2, 3, 4].map((n) => `${pdfDir.replace(/[\\/]+$/, '')}/syn-00${String(n)}-text.pdf`)
}

interface Listed {
  readonly id: string
  readonly contract_number: string
  readonly status: string
  readonly city: { readonly id: string; readonly name_ar: string } | null
}

interface UploadBody {
  readonly id: string
  readonly state: string
  readonly reason_code: string | null
  readonly contract_id: string | null
}

interface Session {
  readonly context: BrowserContext
  readonly page: Page
  readonly origin: string
}

// The sessions below live longer than one test, so what they send outside is collected here and
// checked after each test: the setup's own requests count for the first one.
const external: string[] = []
test.afterEach(() => {
  expect(external, 'requests that left localhost').toEqual([])
})

async function session(browser: Browser, username: string): Promise<Session> {
  const context = await browser.newContext({ locale: 'ar' })
  await guardContext(context, external)
  const page = await context.newPage()
  await signIn(page, username)
  return { context, page, origin: new URL(page.url()).origin }
}

/** What a reader gets for page 1 of a contract: the status and a digest of the picture. */
async function pageOne(page: Page, contractId: string): Promise<string> {
  // In the page, with the session's cookie: the browser digests the bytes it received.
  return page.evaluate(async (path) => {
    const response = await fetch(path, { cache: 'no-store' })
    if (!response.ok) {
      return `${String(response.status)}:`
    }
    const digest = await crypto.subtle.digest('SHA-256', await response.arrayBuffer())
    const hex = Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join('')
    return `${String(response.status)}:${hex}`
  }, `/api/contracts/${contractId}/pages/1/image`)
}

async function uploadState(page: Page, id: string): Promise<UploadBody> {
  const response = await page.request.get(`/api/uploads/${id}`)
  expect(response.status()).toBe(200)
  return (await response.json()) as UploadBody
}

/** Waits until the pipeline has loaded the upload and it waits for the administrator. */
async function waitLoaded(page: Page, id: string): Promise<void> {
  await expect
    .poll(async () => (await uploadState(page, id)).state, { timeout: PIPELINE_MS, intervals: [2_000] })
    .toBe('awaiting_confirmation')
}

type Choice =
  | { readonly kind: 'new'; readonly cityName: string }
  | { readonly kind: 'version' | 'renewal'; readonly target: Listed }

const KIND_RADIO = { new: 'عقد جديد', version: 'نسخة جديدة لعقد موجود', renewal: 'تجديد لعقد موجود' } as const

/** Uploads one file through the form, as the uploader does. Returns the answer of POST /api/uploads. */
async function uploadByForm(page: Page, file: string, choice: Choice): Promise<{ status: number; body: UploadBody }> {
  await page.goto('/uploads')
  const form = page.getByRole('form', { name: 'رفع عقد' })
  await form.getByRole('radio', { name: KIND_RADIO[choice.kind] }).check()
  if (choice.kind === 'new') {
    await form.getByLabel('المدينة').selectOption({ label: choice.cityName })
  } else {
    const picker = form.getByRole('group', { name: 'العقد المستهدف' })
    await picker.getByRole('searchbox').fill(choice.target.contract_number)
    await picker.getByRole('searchbox').press('Enter')
    await picker.getByRole('radio', { name: new RegExp(choice.target.contract_number) }).first().check()
  }
  await form.getByLabel(/ملف العقد/).setInputFiles(file)
  const answer = page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === '/api/uploads')
  await form.getByRole('button', { name: 'رفع الملف' }).click()
  const response = await answer
  expect([200, 202], 'POST /api/uploads answered').toContain(response.status())
  return { status: response.status(), body: (await response.json()) as UploadBody }
}

/** The first row of the uploader's own list (newest first), freshly read. */
async function newestRow(page: Page) {
  await page.goto('/uploads')
  const table = page.getByRole('table', { name: 'ملفاتي المرفوعة' })
  await expect(table).toBeVisible()
  return table.locator('tbody tr').first()
}

/** Opens the one upload that waits in the administrator's list. */
async function openWaiting(admin: Page, expected: { kind: string; uploader: string }) {
  await admin.goto('/admin/uploads')
  const table = admin.getByRole('table', { name: 'الملفات المرفوعة والقرار فيها' })
  const rows = table.locator('tbody tr')
  await expect(rows).toHaveCount(1)
  await expect(rows.first()).toContainText(expected.uploader)
  await expect(rows.first()).toContainText(expected.kind)
  await rows.first().getByRole('button', { name: /^فتح للقرار: الملف ١،/ }).click()
  const panel = admin.getByRole('region', { name: /القرار في ملف مرفوع/ })
  await expect(panel).toBeVisible()
  return panel
}

/** The picture of the uploaded document is really drawn (a decoded image, not a broken one). */
async function expectPictureShown(panel: ReturnType<Page['getByRole']>): Promise<void> {
  const picture = panel.getByRole('img', { name: /^صورة الصفحة .+ من المستند المرفوع$/ })
  await expect(picture).toBeVisible()
  await expect.poll(() => picture.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)).toBe(true)
}

async function reject(admin: Page, panel: ReturnType<Page['getByRole']>, reason: string): Promise<void> {
  await panel.getByLabel('سبب الرفض').selectOption(reason)
  await panel.getByRole('button', { name: 'رفض الملف' }).click()
  const sent = admin.waitForRequest((r) => /\/api\/admin\/uploads\/[0-9a-f-]{36}\/reject$/.test(r.url()))
  const answered = admin.waitForResponse((r) => /\/reject$/.test(r.url()))
  await panel.getByRole('button', { name: 'تأكيد الرفض' }).click()
  expect((await sent).postDataJSON()).toEqual({ reason })
  expect((await answered).status()).toBe(204)
  await expect(admin.getByText(/^رُفض الملف\./)).toBeFocused()
}

/** The terms step of the confirmation: empty required values are filled or marked not stated. */
async function confirmTerms(admin: Page): Promise<Record<string, unknown>> {
  const start = admin.getByLabel('تاريخ البداية (ميلادي)', { exact: true })
  await expect(start).toBeVisible()
  if ((await start.inputValue()) === '') {
    await start.fill('2025-01-01')
  }
  if ((await admin.getByLabel('تاريخ النهاية (ميلادي)', { exact: true }).inputValue()) === '') {
    await admin.getByLabel('تاريخ النهاية غير مذكور في العقد').check()
  }
  if ((await admin.getByLabel('الأجرة السنوية (ريال)', { exact: true }).inputValue()) === '') {
    await admin.getByLabel('الأجرة السنوية غير مذكور في العقد').check()
  }
  const sent = admin.waitForRequest((r) => /\/api\/admin\/pending\/[0-9a-f-]{36}\/confirm$/.test(r.url()))
  const answered = admin.waitForResponse((r) => /\/confirm$/.test(r.url()))
  await admin.getByRole('button', { name: 'تأكيد العقد مع الشروط' }).click()
  const body = (await sent).postDataJSON() as Record<string, unknown>
  expect((await answered).status()).toBe(204)
  return body
}

test.describe.serial('P-23 uploads end to end', () => {
  test.skip(!enabled || pdfDir === '', 'E2E_UPLOADS=1 and E2E_UPLOAD_PDFS are not set (see e2e/README.md)')
  test.setTimeout(PIPELINE_MS * 3)

  let admin: Session
  let uploader: Session
  // The sessions the setup really opened, the administrator's first: the setup can stop early
  // (a missing user variable skips it), and the cleanup must not assume either exists.
  const opened: Session[] = []
  let uploaderName: string
  let uploaderId: string | undefined
  let files: string[]
  /** The uploader's contract that gets the versions, and the one that is renewed. */
  let versioned: Listed
  let renewable: Listed
  let cityName: string

  const grant = async (as: Session, value: boolean): Promise<APIResponse> =>
    as.page.request.patch(`/api/admin/users/${uploaderId ?? ''}`, {
      data: { can_upload: value },
      headers: { Origin: as.origin },
    })

  test.beforeAll(async ({ browser }) => {
    if (!enabled || pdfDir === '') {
      return
    }
    files = pdfs()
    const userA = userFrom('E2E_USER_A')
    admin = await session(browser, userFrom('E2E_ADMIN'))
    opened.push(admin)
    uploaderName = await displayNameOf(admin.page, userA)
    const users = (await (await admin.page.request.get('/api/admin/users')).json()) as {
      items: { id: string; display_name: string }[]
    }
    uploaderId = users.items.find((item) => item.display_name === uploaderName)?.id
    expect(uploaderId).toBeDefined()
    expect((await grant(admin, true)).status()).toBe(200)
    // Signed in after the grant: the session then holds contract:upload.
    uploader = await session(browser, userA)
    opened.push(uploader)
    const meA = await me(uploader.page)
    expect(meA.permissions).toContain('contract:upload')
    expect(meA.permissions).not.toContain('contract:assign_city')
    cityName = meA.cities.at(-1)?.name_ar ?? ''
    expect(cityName).not.toBe('')
    const own = (await (await uploader.page.request.get('/api/contracts?limit=100&scope=upload_target&q=SYN')).json()) as {
      items: Listed[]
    }
    const open = own.items.filter((item) => item.status !== 'renewed')
    expect(open.length, 'user A has two contracts that are not renewed').toBeGreaterThanOrEqual(2)
    versioned = open[0] as Listed
    renewable = open[1] as Listed
    // Nothing waits before the run: each scenario finds exactly its own upload.
    const waiting = (await (await admin.page.request.get('/api/admin/uploads?limit=20')).json()) as { items: unknown[] }
    expect(waiting.items, 'no upload waits on this stack before the run').toEqual([])
  })

  test.afterAll(async () => {
    if (!enabled || pdfDir === '') {
      return
    }
    const [asAdmin, asUploader] = opened
    try {
      // Always leave the seed user without the right, when the setup got as far as naming them.
      if (asAdmin !== undefined && uploaderId !== undefined) {
        await grant(asAdmin, false)
      }
    } finally {
      try {
        await asUploader?.context.close()
      } finally {
        await asAdmin?.context.close()
      }
    }
  })

  test('25. no permission: neither the tab nor the data; no upload to another city’s contract', async ({ browser }) => {
    const other = await session(browser, userFrom('E2E_USER_B'))
    try {
      // A city user: no tab, no screen, no data from any of the routes.
      for (const who of [other.page, uploader.page]) {
        await expect(who.getByRole('navigation', { name: NAV }).getByRole('link', { name: 'الإدارة' })).toHaveCount(0)
        await who.goto('/admin/uploads')
        await expect(who.getByRole('heading', { name: NO_ACCESS })).toBeVisible()
        await expect(who.getByRole('link', { name: 'الملفات المرفوعة' })).toHaveCount(0)
        for (const path of ['/api/admin/uploads?limit=20', '/api/admin/uploads?limit=20&state=all']) {
          const refused = await who.request.get(path)
          expect([403, 404], `${path} answered`).toContain(refused.status())
          expect(await refused.text()).not.toContain('"items"')
        }
      }
      // User B holds no right to upload at all.
      expect((await me(other.page)).permissions).not.toContain('contract:upload')
      const noRight = await other.page.request.get('/api/uploads?limit=20')
      expect([403, 404]).toContain(noRight.status())

      // The uploader may not name a contract of a city that is not theirs: by the picker (no
      // match) and by the API (the same 404 as an unknown contract; nothing is stored).
      const foreign = ((await (await other.page.request.get('/api/contracts?limit=1')).json()) as { items: Listed[] })
        .items[0]
      expect(foreign).toBeDefined()
      await uploader.page.goto('/uploads')
      const form = uploader.page.getByRole('form', { name: 'رفع عقد' })
      await form.getByRole('radio', { name: KIND_RADIO.version }).check()
      const picker = form.getByRole('group', { name: 'العقد المستهدف' })
      await picker.getByRole('searchbox').fill(foreign?.contract_number ?? '')
      await picker.getByRole('searchbox').press('Enter')
      await expect(picker.getByText('لا يوجد عقد مطابق يمكنك الرفع إليه.')).toBeVisible()
      await expect(picker.getByRole('radio')).toHaveCount(0)
      const before = (await (await uploader.page.request.get('/api/uploads?limit=20')).json()) as { items: unknown[] }
      for (const kind of ['version', 'renewal']) {
        const direct = await uploader.page.request.post('/api/uploads', {
          headers: { Origin: uploader.origin },
          multipart: {
            kind,
            contract_id: foreign?.id ?? '',
            file: { name: 'synthetic.pdf', mimeType: 'application/pdf', buffer: Buffer.from('JVBERi0xLjcK', 'base64') },
          },
        })
        expect(direct.status(), `a ${kind} for another city’s contract`).toBe(404)
      }
      const after = (await (await uploader.page.request.get('/api/uploads?limit=20')).json()) as { items: unknown[] }
      expect(after.items).toHaveLength(before.items.length)
    } finally {
      await other.context.close()
    }
  })

  test('26. a version: readers keep the old one until the administrator accepts it', async () => {
    const before = await pageOne(uploader.page, versioned.id)
    const sent = await uploadByForm(uploader.page, files[0] as string, { kind: 'version', target: versioned })
    expect(sent.status).toBe(202)
    await expect(uploader.page.getByText('استُلم الملف وهو في الانتظار. تظهر حالته في القائمة أدناه.')).toBeVisible()
    await waitLoaded(uploader.page, sent.body.id)
    const row = await newestRow(uploader.page)
    await expect(row).toContainText('بانتظار التأكيد')
    await expect(row).toContainText(versioned.contract_number)

    // The reader still gets the old document, with the notice that a newer one waits.
    expect(await pageOne(uploader.page, versioned.id), 'page 1 before the decision').toBe(before)
    await uploader.page.goto(`/contracts/${versioned.id}`)
    await expect(uploader.page.getByText('توجد نسخة أحدث لم تُعالج بعد')).toBeVisible()

    // The uploader reads nothing of the administrator's routes, even for their own upload.
    for (const path of [`/api/admin/uploads/${sent.body.id}`, `/api/admin/uploads/${sent.body.id}/pages/1/image`]) {
      expect([403, 404], `${path} as the uploader`).toContain((await uploader.page.request.get(path)).status())
    }

    // The administrator sees it, with its readings and the pages of the uploaded document.
    const panel = await openWaiting(admin.page, { kind: 'نسخة جديدة لعقد موجود', uploader: uploaderName })
    await expect(panel.getByRole('table', { name: 'القيم المؤكدة للعقد وما قُرئ من النسخة المرفوعة' })).toBeVisible()
    await expect(panel.getByRole('link', { name: versioned.contract_number })).toBeVisible()
    await expectPictureShown(panel)
    const accepted = admin.page.waitForResponse((r) => /\/api\/admin\/uploads\/[0-9a-f-]{36}\/accept$/.test(r.url()))
    await panel.getByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' }).click()
    expect((await accepted).status()).toBe(204)
    await expect(admin.page.getByText(/^قُبلت النسخة .+ وصارت النسخة الحالية\.$/)).toBeFocused()
    await expect(admin.page.getByText('لا توجد ملفات بانتظار القرار.')).toBeVisible()

    // The uploader sees it confirmed; the reader now gets the new document and no notice.
    expect((await uploadState(uploader.page, sent.body.id)).state).toBe('confirmed')
    await expect(await newestRow(uploader.page)).toContainText('مؤكد')
    const after = await pageOne(uploader.page, versioned.id)
    expect(after.startsWith('200:'), 'page 1 after the acceptance is a picture').toBe(true)
    expect(after, 'page 1 after the acceptance is another picture').not.toBe(before)
    await uploader.page.goto(`/contracts/${versioned.id}`)
    await expect(uploader.page.getByRole('heading', { name: new RegExp(versioned.contract_number) })).toBeVisible()
    await expect(uploader.page.getByText('توجد نسخة أحدث لم تُعالج بعد')).toHaveCount(0)
  })

  test('27. a version rejected with a reason: the uploader never sees it, and may upload the file again', async () => {
    const before = await pageOne(uploader.page, versioned.id)
    const sent = await uploadByForm(uploader.page, files[1] as string, { kind: 'version', target: versioned })
    expect(sent.status).toBe(202)
    await waitLoaded(uploader.page, sent.body.id)

    const panel = await openWaiting(admin.page, { kind: 'نسخة جديدة لعقد موجود', uploader: uploaderName })
    await expectPictureShown(panel)
    await reject(admin.page, panel, 'wrong_document')
    // The administrator's own list keeps the reason.
    await admin.page.getByLabel('المعروض').selectOption('all')
    await expect(admin.page.getByRole('table').locator('tbody tr').first()).toContainText('المستند ليس العقد المقصود')

    // The uploader: rejected by the administrator, and nothing of the reason, on the screen or
    // in any answer of their own routes.
    const row = await newestRow(uploader.page)
    await expect(row).toContainText('مرفوض')
    await expect(row).toContainText('رفضه مسؤول النظام. يمكن رفع الملف من جديد بالاختيار الصحيح.')
    await expect(uploader.page.getByText('المستند ليس العقد المقصود')).toHaveCount(0)
    for (const path of ['/api/uploads?limit=20', `/api/uploads/${sent.body.id}`]) {
      const text = await (await uploader.page.request.get(path)).text()
      expect(text, `${path} names no reason of the administrator`).not.toMatch(/wrong_document|decision|"reason"/)
    }
    expect((await uploadState(uploader.page, sent.body.id)).reason_code).toBe('rejected_by_admin')
    // The reader's document did not change.
    expect(await pageOne(uploader.page, versioned.id)).toBe(before)

    // The same file again: accepted as a new upload (202), not answered with the rejected one.
    const again = await uploadByForm(uploader.page, files[1] as string, { kind: 'version', target: versioned })
    expect(again.status, 'the same file after a rejection').toBe(202)
    expect(again.body.id).not.toBe(sent.body.id)
    await waitLoaded(uploader.page, again.body.id)
    await expect(await newestRow(uploader.page)).toContainText('بانتظار التأكيد')
    // Decided too, so the next scenario finds only its own upload.
    await reject(admin.page, await openWaiting(admin.page, { kind: 'نسخة جديدة لعقد موجود', uploader: uploaderName }), 'other')
    expect(await pageOne(uploader.page, versioned.id)).toBe(before)
  })

  test('28. a new contract: confirmed from the prefilled screen, in the uploader’s city', async () => {
    const sent = await uploadByForm(uploader.page, files[2] as string, { kind: 'new', cityName })
    expect(sent.status).toBe(202)
    await waitLoaded(uploader.page, sent.body.id)
    // Until the confirmation the uploader reads nothing of the contract.
    const waitingId = (await uploadState(uploader.page, sent.body.id)).contract_id

    const panel = await openWaiting(admin.page, { kind: 'عقد جديد', uploader: uploaderName })
    await expectPictureShown(panel)
    await expect(panel.getByRole('button', { name: 'قبول النسخة واعتمادها نسخة حالية' })).toHaveCount(0)
    await panel.getByRole('link', { name: 'متابعة إلى تأكيد العقد' }).click()
    await expect(admin.page).toHaveURL(new RegExp(`/admin/pending\\?upload=${sent.body.id}$`))

    const row = admin.page.getByRole('table', { name: 'عقود بانتظار تأكيد المدينة' }).locator('tbody tr').first()
    await expect(row.getByRole('note')).toContainText('المدينة معبأة مما اختاره الرافع.')
    await expect(row.getByLabel('المدينة').locator('option:checked')).toHaveText(cityName)
    await expect(row.getByLabel(/يجدد عقد رقم/)).toHaveValue('')
    const number = `SYN-E2E-N${RUN}`
    await row.getByLabel('رقم العقد').fill(number)
    await row.getByRole('button', { name: 'متابعة إلى الشروط' }).click()
    const body = await confirmTerms(admin.page)
    expect(body['contract_number']).toBe(number)
    expect(body).not.toHaveProperty('renews_contract_id')
    await expect(admin.page.getByText(new RegExp(`تم تأكيد العقد .+ المدينة ${cityName}`))).toBeVisible()
    expect(new URL(admin.page.url()).search).toBe('')

    // The uploader: confirmed, with a link to the contract they can now read.
    const state = await uploadState(uploader.page, sent.body.id)
    expect(state.state).toBe('confirmed')
    const mine = await newestRow(uploader.page)
    await expect(mine).toContainText('مؤكد')
    await mine.getByRole('link', { name: 'فتح العقد' }).click()
    await expect(uploader.page.getByRole('heading', { name: new RegExp(number) })).toBeVisible()
    if (waitingId !== null) {
      expect(state.contract_id).toBe(waitingId)
    }
  })

  test('29. a renewal: confirmed from the prefilled screen, linked to the contract it renews', async () => {
    const sent = await uploadByForm(uploader.page, files[3] as string, { kind: 'renewal', target: renewable })
    expect(sent.status).toBe(202)
    await waitLoaded(uploader.page, sent.body.id)

    const panel = await openWaiting(admin.page, { kind: 'تجديد لعقد موجود', uploader: uploaderName })
    await expectPictureShown(panel)
    await panel.getByRole('link', { name: 'متابعة إلى تأكيد العقد' }).click()
    await expect(admin.page).toHaveURL(new RegExp(`/admin/pending\\?upload=${sent.body.id}$`))

    const row = admin.page.getByRole('table', { name: 'عقود بانتظار تأكيد المدينة' }).locator('tbody tr').first()
    await expect(row.getByRole('note')).toContainText('المدينة والعقد المجدَّد معبآن مما اختاره الرافع.')
    await expect(row.getByLabel('المدينة').locator('option:checked')).toHaveText(renewable.city?.name_ar ?? '')
    const renews = row.getByLabel(/يجدد عقد رقم/)
    await expect(renews).toHaveValue(renewable.id)
    // The number of the contract to renew, from the server, not only its ID.
    await expect(row.getByText(new RegExp(`العقد الذي اختاره الرافع للتجديد: رقم\\s*${renewable.contract_number}`))).toBeVisible()
    const number = `SYN-E2E-R${RUN}`
    await row.getByLabel('رقم العقد').fill(number)
    await row.getByRole('button', { name: 'متابعة إلى الشروط' }).click()
    const body = await confirmTerms(admin.page)
    expect(body['renews_contract_id']).toBe(renewable.id)
    expect(body['contract_number']).toBe(number)

    expect((await uploadState(uploader.page, sent.body.id)).state).toBe('confirmed')
    await expect(await newestRow(uploader.page)).toContainText('مؤكد')
    // The renewed contract now points to the new one, for a reader.
    await uploader.page.goto(`/contracts/${renewable.id}`)
    await expect(uploader.page.getByText(/منتهي — تم تجديده بعقد رقم/)).toBeVisible()
    await expect(uploader.page.getByRole('link', { name: number })).toBeVisible()
    // Renewed once: it is no longer offered as the target of another renewal.
    await uploader.page.goto('/uploads')
    const form = uploader.page.getByRole('form', { name: 'رفع عقد' })
    await form.getByRole('radio', { name: KIND_RADIO.renewal }).check()
    const picker = form.getByRole('group', { name: 'العقد المستهدف' })
    await picker.getByRole('searchbox').fill(renewable.contract_number)
    await picker.getByRole('searchbox').press('Enter')
    const target = picker.getByRole('radio', { name: new RegExp(renewable.contract_number) }).first()
    await expect(target).toBeDisabled()
    await expect(picker.getByText('مجدد من قبل').first()).toBeVisible()
  })
})
