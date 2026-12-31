import { expect, test as base, type BrowserContext, type Page } from '@playwright/test'

/** A user name from the environment, or a skip that names the missing variable. */
export function userFrom(variable: string): string {
  const value = process.env[variable]
  base.skip(value === undefined || value === '', `${variable} is not set (see e2e/README.md)`)
  return value ?? ''
}

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]'])

/**
 * Aborts every request of `context` that would leave localhost and adds it to `external`. The
 * fixture below does it for the test's own context; a context a test opens itself needs it too.
 */
export async function guardContext(context: BrowserContext, external: string[]): Promise<void> {
  await context.route('**/*', async (route) => {
    const url = new URL(route.request().url())
    if (url.protocol === 'data:' || url.protocol === 'blob:' || LOCAL_HOSTS.has(url.hostname)) {
      await route.continue()
    } else {
      external.push(`${url.protocol}//${url.host}`)
      await route.abort('blockedbyclient')
    }
  })
}

/**
 * Every test runs with a guard: a request to any host other than localhost is aborted and fails
 * the test (fonts, CDNs, analytics, or anything else leaving the machine).
 */
export const test = base.extend<{ externalRequests: string[] }>({
  externalRequests: [
    async ({ context }, use) => {
      const external: string[] = []
      await guardContext(context, external)
      await use(external)
      expect(external, 'requests that left localhost').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }

interface DevUser {
  readonly username: string
  readonly display_name: string
}

/** The display name the login screen shows for `username` (from the dev users list). */
export async function displayNameOf(page: Page, username: string): Promise<string> {
  const response = await page.request.get('/api/auth/dev-users')
  expect(response.status()).toBe(200)
  const body = (await response.json()) as { users: DevUser[] }
  const user = body.users.find((item) => item.username === username)
  if (user === undefined) {
    throw new Error(`no development user with the configured name`)
  }
  return user.display_name
}

/** Signs in through the login screen and waits for the main menu. */
export async function signIn(page: Page, username: string): Promise<void> {
  const name = await displayNameOf(page, username)
  await page.goto('/login')
  await page.getByRole('button', { name, exact: true }).click()
  await expect(page.getByRole('navigation', { name: 'التنقل الرئيسي' })).toBeVisible()
}

export interface MeBody {
  readonly cities: { readonly name_ar: string }[]
  readonly permissions: string[]
}

export async function me(page: Page): Promise<MeBody> {
  const response = await page.request.get('/api/me')
  expect(response.status()).toBe(200)
  return (await response.json()) as MeBody
}

export const NOT_FOUND_TEXT = 'العقد غير موجود أو لا تملك صلاحية الوصول إليه'
export const ARABIC_DIGIT = /[٠-٩]/
