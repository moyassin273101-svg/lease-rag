// Saved conversations (P-24), every API answer given by the test in the shapes of section 9 of
// docs/design/p24-chat-archive-design.md: saving, reopening, deleting, the narrow screen, the
// keyboard and axe. Needs only the Vite dev server. The flow against the real API is
// chat-archive.spec.ts. Synthetic values only.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { expect, test } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const CONTRACT = '00000000-0000-4000-8000-000000002001'
const NEW_ID = '00000000-0000-4000-8000-00000000c999'
const WHEN = '2026-12-28T09:00:00Z'
const idOf = (n: number) => `00000000-0000-4000-8000-00000000c${String(n).padStart(3, '0')}`

interface Sent {
  readonly messages: readonly { readonly content: string }[]
  readonly save?: boolean
  readonly conversation_id?: string
}

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

const summary = (id: string, title: string) => ({
  id,
  title,
  last_message_at: WHEN,
  expires_at: '2027-03-28T09:00:00Z',
  message_count: 4,
})

function detail(id: string) {
  return {
    ...summary(id, 'سؤال محفوظ'),
    created_at: WHEN,
    max_messages: 100,
    messages: [
      { position: 1, role: 'user', content: 'سؤال محفوظ', created_at: WHEN },
      {
        position: 2,
        role: 'assistant',
        hidden: false,
        content: id === NEW_ID ? 'جواب المحادثة الجديدة [1]' : 'جواب محفوظ [1]',
        created_at: WHEN,
        results: [
          {
            tool: 'list_contracts',
            rows: [
              {
                ref: 'c1',
                index: 1,
                contract_id: CONTRACT,
                contract_number: 'SYN-2001',
                city_name: 'الرياض',
                status: 'active',
                start_date: '2025-01-01',
                end_date: null,
                annual_rent: 48000,
              },
            ],
          },
        ],
        citations: [
          { contract_id: CONTRACT, contract_number: 'SYN-2001', city_name: 'الرياض', page: 3, status: 'active' },
        ],
      },
      { position: 3, role: 'user', content: 'سؤال آخر محفوظ', created_at: WHEN },
      { position: 4, role: 'assistant', hidden: true, created_at: WHEN },
    ],
  }
}

/** A small archive in the test's memory. Returns the bodies of the questions sent. */
async function stubApi(page: Page, count: number): Promise<Sent[]> {
  let rows = Array.from({ length: count }, (_, n) => summary(idOf(n + 1), `محادثة ${String(n + 1)}`))
  const sent: Sent[] = []
  await page.route(
    (url) => url.pathname.startsWith('/api/'),
    async (route) => {
      const request = route.request()
      const url = new URL(request.url())
      const id = url.pathname.split('/')[4]
      if (url.pathname === '/api/health/live') {
        await route.fulfill({ json: { status: 'ok' } })
      } else if (url.pathname === '/api/me') {
        await route.fulfill({
          json: { display_name: 'قارئ تجريبي', cities: [], permissions: ['contract:read'] },
        })
      } else if (url.pathname === '/api/chat') {
        const body = request.postDataJSON() as Sent
        sent.push(body)
        const kept = body.conversation_id ?? NEW_ID
        if (body.save === true && !rows.some((item) => item.id === kept)) {
          rows = [summary(kept, body.messages[0]?.content ?? ''), ...rows]
        }
        await route.fulfill({
          contentType: 'text/event-stream',
          body:
            sse('delta', { text: `جواب ${String(sent.length)}` }) +
            sse('citations', []) +
            sse('done', {
              request_id: 'e2e',
              ungrounded_numbers: 0,
              ...(body.save === true ? { conversation_id: kept, saved: true } : {}),
            }),
        })
      } else if (url.pathname.startsWith('/api/chat/conversations')) {
        if (request.method() === 'DELETE') {
          const deleted = id === undefined ? rows.length : 1
          rows = id === undefined ? [] : rows.filter((item) => item.id !== id)
          await (id === undefined
            ? route.fulfill({ json: { deleted } })
            : route.fulfill({ status: 204 }))
        } else if (id !== undefined) {
          await (rows.some((item) => item.id === id)
            ? route.fulfill({ json: detail(id) })
            : route.fulfill({ status: 404, json: { error: { code: 'not_found' } } }))
        } else {
          const from = Number(url.searchParams.get('cursor') ?? '0')
          const to = from + Number(url.searchParams.get('limit'))
          await route.fulfill({
            json: {
              items: rows.slice(from, to),
              next_cursor: to < rows.length ? String(to) : null,
              total: rows.length,
              max_conversations: 200,
            },
          })
        }
      } else {
        await route.fulfill({ status: 404, json: {} })
      }
    },
  )
  return sent
}

async function axe(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

const list = (page: Page) => page.getByRole('list', { name: 'المحادثات المحفوظة' })

test('chat archive: saved by default, reopened, continued and deleted (mocked API)', async ({ page }) => {
  const output: string[] = []
  page.on('console', (message) => output.push(message.text()))
  const sent = await stubApi(page, 23)
  await page.goto('/chat')
  await expect(list(page).getByRole('listitem')).toHaveCount(20)
  await page.getByRole('button', { name: 'عرض المزيد' }).click()
  await expect(list(page).getByRole('listitem')).toHaveCount(23)
  await expect(page.getByTestId('chat-saving')).toContainText('٩٠ يومًا من آخر رسالة')
  expect(await axe(page), 'a new conversation').toEqual([])

  const field = page.getByLabel('سؤالك')
  await field.fill('سؤال أول')
  await field.press('Enter')
  await expect(page.getByText('جواب 1')).toBeVisible()
  await expect(page).toHaveURL(new RegExp(`/chat/${NEW_ID}$`))
  await expect(list(page).getByRole('link', { name: /سؤال أول/ })).toHaveAttribute('aria-current', 'page')
  await field.fill('سؤال ثان')
  await field.press('Enter')
  await expect(page.getByText('جواب 2')).toBeVisible()
  expect(sent).toEqual([
    { messages: [{ role: 'user', content: 'سؤال أول' }], save: true },
    { messages: [{ role: 'user', content: 'سؤال ثان' }], save: true, conversation_id: NEW_ID },
  ])

  await list(page).getByRole('link', { name: /محادثة 2 / }).click()
  await expect(page.getByText('جواب محفوظ [1]')).toBeVisible()
  await expect(page.getByText('جواب 1')).toHaveCount(0)
  await expect(page.getByText('القيم كما كانت في تاريخ الرد: ٢٨ ديسمبر ٢٠٢٦')).toHaveCount(1)
  await expect(page.getByText('هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك')).toBeVisible()
  expect(await axe(page), 'a reopened conversation').toEqual([])
  await page.getByRole('button', { name: 'عرض العقد SYN-2001، ساري، صفحة ٣' }).click()
  await expect(page.getByRole('region', { name: 'صفحة العقد' })).toBeVisible()
  expect(await axe(page), 'the page panel without a snippet').toEqual([])
  await page.keyboard.press('Escape')

  // The browser's back button opens the conversation before it, read again from the server.
  const readAgain = page.waitForRequest(
    (r) => r.method() === 'GET' && new URL(r.url()).pathname === `/api/chat/conversations/${NEW_ID}`,
  )
  await page.goBack()
  await readAgain
  await expect(page).toHaveURL(new RegExp(`/chat/${NEW_ID}$`))
  await expect(page.getByText('جواب المحادثة الجديدة [1]')).toBeVisible()
  await expect(page.getByText('جواب محفوظ [1]')).toHaveCount(0)

  await page.getByRole('button', { name: 'حذف كل المحادثات' }).click()
  expect(await axe(page), 'the confirmation step').toEqual([])
  await page.getByRole('button', { name: 'نعم، احذف الكل' }).click()
  await expect(page.getByText('لا توجد محادثات محفوظة.')).toBeVisible()
  await expect(page.getByText('جواب المحادثة الجديدة [1]')).toHaveCount(0)
  await expect(page).toHaveURL(/\/chat$/)

  const stored = await page.evaluate(() => localStorage.length + sessionStorage.length)
  expect(stored).toBe(0)
  expect(output.filter((line) => /سؤال|جواب|محادثة/.test(line))).toEqual([])
})

test('chat archive by keyboard: not saving, opening, deleting with a way back (mocked API)', async ({
  page,
}) => {
  const sent = await stubApi(page, 2)
  await page.goto('/chat')
  await expect(list(page).getByRole('listitem')).toHaveCount(2)
  const tabTo = async (name: string, role: 'button' | 'link' | 'checkbox') => {
    const target = page.getByRole(role, { name, exact: role !== 'link' })
    for (let step = 0; step < 30; step += 1) {
      if (await target.evaluate((element) => element === document.activeElement)) {
        break
      }
      await page.keyboard.press('Tab')
    }
    await expect(target).toBeFocused()
  }

  await tabTo('حذف المحادثة: محادثة 1', 'button')
  await page.keyboard.press('Enter')
  await expect(page.getByRole('button', { name: 'نعم، احذف' })).toBeFocused()
  await page.keyboard.press('Escape')
  await expect(page.getByRole('button', { name: 'حذف المحادثة: محادثة 1' })).toBeFocused()
  await page.keyboard.press('Enter')
  await page.keyboard.press('Enter')
  await expect(page.getByText('حُذفت المحادثة.')).toBeFocused()
  await expect(list(page).getByRole('listitem')).toHaveCount(1)

  await tabTo('محادثة 2', 'link')
  await page.keyboard.press('Enter')
  await expect(page.getByText('جواب محفوظ [1]')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'المحادثة', exact: true })).toBeFocused()

  await page.keyboard.press('Shift+Tab')
  await tabTo('محادثة جديدة', 'button')
  await page.keyboard.press('Enter')
  await expect(page.getByLabel('سؤالك')).toBeFocused()
  await expect(page).toHaveURL(/\/chat$/)

  await page.keyboard.press('Shift+Tab')
  await expect(page.getByRole('checkbox', { name: 'لا تحفظ هذه المحادثة' })).toBeFocused()
  await page.keyboard.press('Space')
  await expect(page.getByTestId('chat-saving')).toContainText('غير محفوظة')
  await page.keyboard.press('Tab')
  await page.keyboard.type('سؤال غير محفوظ')
  await page.keyboard.press('Enter')
  await expect(page.getByText('جواب 1')).toBeVisible()
  expect(sent).toEqual([{ messages: [{ role: 'user', content: 'سؤال غير محفوظ' }] }])
  await expect(list(page).getByRole('listitem')).toHaveCount(1)
  expect(await axe(page), 'a conversation that is not saved').toEqual([])
})

test.describe('a narrow screen', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('the list opens and closes (mocked API)', async ({ page }) => {
    await stubApi(page, 3)
    await page.goto('/chat')
    const toggle = page.getByRole('button', { name: 'عرض القائمة' })
    await expect(toggle).toHaveAttribute('aria-expanded', 'false')
    await expect(list(page)).toBeHidden()
    expect(await axe(page), 'closed').toEqual([])

    await toggle.click()
    await expect(list(page)).toBeVisible()
    expect(await axe(page), 'open').toEqual([])
    await list(page).getByRole('link', { name: /محادثة 2/ }).click()
    await expect(page.getByText('جواب محفوظ [1]')).toBeVisible()
    await expect(list(page)).toBeHidden()
    await expect(page.getByRole('heading', { name: 'المحادثة', exact: true })).toBeFocused()
    // Nothing is wider than the screen.
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  })
})
