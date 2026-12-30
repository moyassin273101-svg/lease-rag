// Enter sends the chat question. POST /api/chat is answered by the test (a fixed event stream),
// so the scenario runs on a stack with or without a chat model, and so is the list of saved
// conversations (P-24, e2e/chat-archive-stubbed.spec.ts); everything else is the real API.
// The keys are real key presses: the field's own handling of Enter and Shift + Enter is checked,
// and so is the new line the browser makes.
import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { expect, signIn, test, userFrom } from './support'

const TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']
const ENTER_HINT = 'Enter للإرسال، وShift + Enter لسطر جديد.'
const PRIVACY_HINT = 'يُرسل نص السؤال في متن الطلب فقط، ولا يُوضع في عنوان الصفحة.'
const ANSWER = 'إجابة تجريبية.'

function sse(event: string, data: unknown): string {
  return `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
}

/** Answers every chat request with one fixed answer; returns the questions that were sent. */
async function stubChat(page: Page): Promise<string[]> {
  const questions: string[] = []
  await page.route('**/api/chat/conversations?*', (route) =>
    route.fulfill({ json: { items: [], next_cursor: null, total: 0, max_conversations: 200 } }),
  )
  await page.route('**/api/chat', async (route) => {
    const body = route.request().postDataJSON() as { messages: { content: string }[] }
    questions.push(body.messages.at(-1)?.content ?? '')
    await route.fulfill({
      status: 200,
      contentType: 'text/event-stream',
      body: sse('delta', { text: ANSWER }) + sse('citations', []) + sse('done', { request_id: 'e2e' }),
    })
  })
  return questions
}

async function axe(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(TAGS).analyze()
  return result.violations.map((violation) => violation.id)
}

test('30. chat by keyboard only: Enter sends, Shift + Enter makes a new line, focus stays', async ({
  page,
}) => {
  await signIn(page, userFrom('E2E_USER_A'))
  const questions = await stubChat(page)
  await page.goto('/chat')
  const field = page.getByLabel('سؤالك')
  await expect(field).toBeEnabled()

  // Reach the field with Tab alone.
  for (let step = 0; step < 40; step += 1) {
    if (await field.evaluate((element) => element === document.activeElement)) {
      break
    }
    await page.keyboard.press('Tab')
  }
  await expect(field).toBeFocused()
  await expect(field).toHaveAccessibleDescription(`${ENTER_HINT} ${PRIVACY_HINT}`)
  expect(await axe(page), 'axe on the chat screen with the hint').toEqual([])

  // Enter on an empty field sends nothing and makes no line.
  await page.keyboard.press('Enter')
  await expect(field).toHaveValue('')

  await page.keyboard.type('سطر أول')
  await page.keyboard.press('Shift+Enter')
  await page.keyboard.type('سطر ثان')
  await expect(field).toHaveValue('سطر أول\nسطر ثان')
  // Ctrl + Enter is not a send.
  await page.keyboard.press('Control+Enter')
  expect(questions).toEqual([])

  await page.keyboard.press('Enter')
  const answers = page.locator('.message--assistant')
  await expect(answers).toHaveCount(1)
  await expect(answers.first().locator('.message__text')).toHaveText(ANSWER)
  expect(questions).toEqual(['سطر أول\nسطر ثان'])
  await expect(field).toHaveValue('')
  // The next question can be typed at once.
  await expect(field).toBeFocused()
  await page.keyboard.type('سؤال ثان')
  await page.keyboard.press('Enter')
  await expect(answers).toHaveCount(2)
  expect(questions).toHaveLength(2)
  expect(questions[1]).toBe('سؤال ثان')
  await expect(field).toBeFocused()

  // An answer without citations: the text alone, no sources list and no warning.
  await expect(page.getByRole('list', { name: 'مراجع الإجابة' })).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  expect(await axe(page), 'axe on the chat screen with answers').toEqual([])
  expect(new URL(page.url()).search).toBe('')
})

test.describe('a touch device', () => {
  // The fixture's own context, so the guard against requests leaving localhost applies here too.
  test.use({ hasTouch: true, isMobile: true, viewport: { width: 412, height: 915 } })

  test('31. chat on a touch device: Enter makes a new line, the button sends', async ({ page }) => {
    await signIn(page, userFrom('E2E_USER_A'))
    const questions = await stubChat(page)
    await page.goto('/chat')
    expect(await page.evaluate(() => window.matchMedia('(pointer: coarse)').matches)).toBe(true)
    const field = page.getByLabel('سؤالك')
    await expect(field).toBeEnabled()
    await expect(page.getByText(ENTER_HINT)).toHaveCount(0)
    await expect(field).toHaveAccessibleDescription(PRIVACY_HINT)

    await field.focus()
    await page.keyboard.type('سطر أول')
    await page.keyboard.press('Enter')
    await page.keyboard.type('سطر ثان')
    await expect(field).toHaveValue('سطر أول\nسطر ثان')
    expect(questions).toEqual([])

    await page.getByRole('button', { name: 'إرسال' }).tap()
    await expect(page.locator('.message--assistant .message__text')).toHaveText(ANSWER)
    expect(questions).toEqual(['سطر أول\nسطر ثان'])
    expect(await axe(page), 'axe on the chat screen on a touch device').toEqual([])
  })
})
