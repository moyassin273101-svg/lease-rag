// Saved conversations (P-24) against the real API and database (migration 0038): save, reopen
// after a reload, continue, delete, and an answer hidden once the user loses a contract's city.
// Contract: section 9 of docs/design/p24-chat-archive-design.md. Nothing is stubbed; the chat
// model is the backend's FakeProvider. Scenario 33 takes a city from user A and gives it back
// (also in `finally`), so run it on a disposable stack. Synthetic data only.
//
// The chat limit is 10 questions a minute for a user: scenarios 8, 17 and 18 ask 4 as user A just
// before, and these two ask 4 more. Do not add questions here without counting.
import type { Page } from '@playwright/test'

import { displayNameOf, expect, guardContext, signIn, test, userFrom } from './support'

const QUESTION = 'من يتحمل صيانة المصاعد في العقد؟'
const FOLLOW_UP = 'وهل صيانة المصاعد طوال مدة الإيجار؟'
const HIDDEN = 'هذا الرد يستند إلى عقود لم تعد ضمن صلاحياتك'
const AS_OF = /^القيم كما كانت في تاريخ الرد: [٠-٩]+ \S+ [٠-٩]{4} — حالة العقد بجانب المرجع هي حالته عند فتح المحادثة$/
const GONE = 'هذه المحادثة غير موجودة أو حُذفت.'
const UUID = '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
const SAVED_ADDRESS = new RegExp(`/chat/${UUID}$`)
const LIST = '/api/chat/conversations'

interface Stored {
  readonly message_count: number
  readonly messages: readonly Record<string, unknown>[]
}

const answers = (page: Page) => page.locator('.message--assistant')
const chips = (page: Page) => page.getByRole('button', { name: /^عرض العقد / })
const list = (page: Page) => page.getByRole('list', { name: 'المحادثات المحفوظة' })

/** The chat needs a model: CI has one, so a stack without it fails there and is skipped elsewhere. */
function requireModel(status: number): void {
  if (status === 503) {
    expect(process.env['E2E_CHAT_MODEL'], 'the stack should have a chat model').toBeUndefined()
    test.skip(true, 'no chat model configured (LEASE_LLM_PROVIDER)')
  }
  expect(status).toBe(200)
}

/** Sends a question and waits for its whole answer; returns the body that was sent. */
async function ask(page: Page, text: string): Promise<unknown> {
  const before = await answers(page).count()
  const answered = page.waitForResponse(
    (r) => new URL(r.url()).pathname === '/api/chat' && r.request().method() === 'POST',
  )
  const field = page.getByLabel('سؤالك')
  await field.fill(text)
  await field.press('Enter')
  const response = await answered
  requireModel(response.status())
  await expect(answers(page)).toHaveCount(before + 1)
  await expect(page.locator('.chat__messages')).toHaveAttribute('aria-busy', 'false')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByText('لم تُحفظ هذه المحادثة')).toHaveCount(0)
  return response.request().postDataJSON()
}

/** The ID the page got with the answer (`done`): it is the last part of the address. */
async function savedId(page: Page): Promise<string> {
  await expect(page).toHaveURL(SAVED_ADDRESS)
  return new URL(page.url()).pathname.split('/')[2] ?? ''
}

async function savedCount(page: Page): Promise<number> {
  const response = await page.request.get(LIST)
  expect(response.status()).toBe(200)
  return ((await response.json()) as { total: number }).total
}

async function read(page: Page, id: string): Promise<Stored> {
  const response = await page.request.get(`${LIST}/${id}`)
  expect(response.status()).toBe(200)
  return (await response.json()) as Stored
}

/** Leaves the user without the conversations a scenario made, also when it failed. */
async function removeConversation(page: Page, id: string | null): Promise<void> {
  if (id !== null) {
    await page.request.delete(`${LIST}/${id}`, {
      headers: { Origin: new URL(page.url()).origin },
    })
  }
}

test('32. a saved conversation: saved, reopened after a reload, continued and deleted (real API)', async ({
  page,
  browser,
  externalRequests,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  await page.goto('/chat')
  await expect(page.getByTestId('chat-saving')).toContainText('الحفظ مفعّل')
  let id: string | null = null
  try {
    // A greeting starts no conversation, and the page says nothing about saving it.
    const total = await savedCount(page)
    await ask(page, 'السلام عليكم')
    await expect(page).toHaveURL(/\/chat$/)
    expect(await savedCount(page)).toBe(total)

    // Saved: the server's ID, and only the ID, goes into the address.
    expect(await ask(page, QUESTION)).toEqual({ messages: [{ role: 'user', content: QUESTION }], save: true })
    id = await savedId(page)
    expect(await savedCount(page)).toBe(total + 1)
    const entry = list(page).locator(`a[href="/chat/${id}"]`)
    await expect(entry).toHaveAttribute('aria-current', 'page')
    await expect(entry).toContainText('من يتحمل صيانة المصاعد')
    await expect(chips(page).first()).toBeVisible()
    const answer = (await answers(page).last().locator('.message__text').innerText()).trim()
    const chip = await chips(page).first().getAttribute('aria-label')

    // Reopened from the server: the same answer, its date, and a chip that opens the page.
    await page.reload()
    await expect(answers(page)).toHaveCount(1)
    await expect(answers(page).locator('.message__text')).toHaveText(answer)
    await expect(answers(page).getByText(AS_OF)).toBeVisible()
    await expect(chips(page).first()).toHaveAttribute('aria-label', chip ?? '')
    await chips(page).first().click()
    const panel = page.getByRole('region', { name: 'صفحة العقد' })
    await expect(panel.getByRole('link', { name: 'فتح العقد' })).toHaveAttribute(
      'href',
      new RegExp(`^/contracts/${UUID}$`),
    )
    await page.keyboard.press('Escape')

    // Continued: the new question and the ID, no history; the same conversation grows.
    expect(await ask(page, FOLLOW_UP)).toEqual({
      messages: [{ role: 'user', content: FOLLOW_UP }],
      save: true,
      conversation_id: id,
    })
    expect(await savedId(page)).toBe(id)
    const stored = await read(page, id)
    expect(stored.message_count).toBe(4)
    expect(stored.messages.map((message) => message['role'])).toEqual([
      'user',
      'assistant',
      'user',
      'assistant',
    ])
    await page.reload()
    await expect(answers(page)).toHaveCount(2)

    // The ID is no proof of access: user B gets the answer of an unknown conversation.
    const contextB = await browser.newContext()
    await guardContext(contextB, externalRequests)
    const pageB = await contextB.newPage()
    await signIn(pageB, userFrom('E2E_USER_B'))
    expect((await pageB.request.get(`${LIST}/${id}`)).status()).toBe(404)
    await pageB.goto(`/chat/${id}`)
    await expect(pageB.getByRole('alert')).toHaveText(GONE)
    await expect(pageB.getByText('صيانة المصاعد')).toHaveCount(0)
    await contextB.close()

    // Deleted after the confirmation step: off the list, off the screen, gone from the server.
    const row = list(page).getByRole('listitem').filter({ has: page.locator(`a[href="/chat/${id}"]`) })
    await row.getByRole('button', { name: /^حذف المحادثة: / }).click()
    const deleted = page.waitForResponse((r) => r.request().method() === 'DELETE')
    await row.getByRole('button', { name: 'نعم، احذف' }).click()
    expect((await deleted).status()).toBe(204)
    await expect(page.getByText('حُذفت المحادثة.')).toBeVisible()
    await expect(entry).toHaveCount(0)
    await expect(answers(page)).toHaveCount(0)
    await expect(page).toHaveURL(/\/chat$/)
    expect((await page.request.get(`${LIST}/${id}`)).status()).toBe(404)
    await page.goto(`/chat/${id}`)
    await expect(page.getByRole('alert')).toHaveText(GONE)
  } finally {
    await removeConversation(page, id)
  }
})

test('33. an answer is hidden once the user loses the city of its contract (real API)', async ({
  page,
  browser,
  externalRequests,
}) => {
  const userA = userFrom('E2E_USER_A')
  const contextAdmin = await browser.newContext()
  await guardContext(contextAdmin, externalRequests)
  const admin = await contextAdmin.newPage()
  await signIn(admin, userFrom('E2E_ADMIN'))
  const target = await displayNameOf(admin, userA)
  const users = (await (await admin.request.get('/api/admin/users')).json()) as {
    items: { id: string; display_name: string; cities: { id: string; name_ar: string }[] }[]
  }
  const listed = users.items.find((item) => item.display_name === target)
  if (listed === undefined) {
    throw new Error('user A is not in the list of users')
  }
  const setCities = async (cityIds: string[]) =>
    (
      await admin.request.patch(`/api/admin/users/${listed.id}`, {
        data: { city_ids: cityIds },
        headers: { Origin: new URL(admin.url()).origin },
      })
    ).status()
  const before = listed.cities.map((city) => city.id)

  await signIn(page, userA)
  await page.goto('/chat')
  let id: string | null = null
  try {
    await ask(page, QUESTION)
    id = await savedId(page)
    await expect(chips(page).first()).toBeVisible()
    const answer = (await answers(page).locator('.message__text').innerText()).trim()
    const cited = (await read(page, id)).messages[1]?.['citations'] as { city_name: string }[]
    const lost = cited[0]?.city_name
    const kept = listed.cities.filter((city) => city.name_ar !== lost).map((city) => city.id)
    expect(kept, 'the cited contract is in one of the cities of user A').toHaveLength(before.length - 1)

    expect(await setCities(kept)).toBe(200)
    // The session goes on; the next read is already without the city.
    const hidden = (await read(page, id)).messages[1]
    expect(Object.keys(hidden ?? {}).sort()).toEqual(['created_at', 'hidden', 'position', 'role'])
    expect(hidden?.['hidden']).toBe(true)
    await page.reload()
    // The question is the user's own and stays; of the answer only the one sentence is left.
    await expect(page.locator('.message--user')).toContainText(QUESTION)
    await expect(answers(page)).toHaveCount(1)
    await expect(answers(page).locator('p:not(.message__role)')).toHaveText([HIDDEN])
    await expect(chips(page)).toHaveCount(0)
    await expect(page.getByText(answer)).toHaveCount(0)

    // Access is checked at every read: with the city back, the answer is back.
    expect(await setCities(before)).toBe(200)
    await page.reload()
    await expect(answers(page).locator('.message__text')).toHaveText(answer)
    await expect(page.getByText(HIDDEN)).toHaveCount(0)
  } finally {
    // Always give the seed user the cities back (idempotent when the step above did it).
    expect(await setCities(before)).toBe(200)
    await removeConversation(page, id)
    await contextAdmin.close()
  }
})
