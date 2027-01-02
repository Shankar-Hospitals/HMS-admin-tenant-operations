import { expect, test, type Page } from '@playwright/test'

/** HMS-R055: what renews a session is in a cookie no script can read, and renewing and signing out still work, in several tabs. */
async function signIn(page: Page) {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill('e2e_admin_task7')
  await page.getByLabel('Password', { exact: true }).fill('E2eAdmin@123')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL('/dashboard')
}

/** As if the access token had run out on the server: same contents, so the page still sends it, but it is refused. */
const spoil = (page: Page) => page.evaluate(() => {
  const stored = JSON.parse(localStorage.getItem('hospital-auth')!)
  stored.state.accessToken = stored.state.accessToken.replace(/\.[^.]*$/, '.refused')
  localStorage.setItem('hospital-auth', JSON.stringify(stored))
})

test('scripts cannot read what renews the session; renewing, several tabs and signing out work', async ({ page, context }) => {
  await signIn(page)
  const readable = await page.evaluate(() => JSON.stringify({ ...localStorage }) + JSON.stringify({ ...sessionStorage }) + document.cookie)
  const cookie = (await context.cookies(new URL('/api/v1/auth', page.url()).href)).find(c => c.name === 'hms_refresh')
  expect(cookie).toMatchObject({ httpOnly: true, sameSite: 'Strict', path: '/api/v1/auth' })
  expect(readable).not.toContain(cookie!.value)
  expect(readable).not.toMatch(/refresh/i)

  await spoil(page)
  const renewed = page.waitForResponse(r => r.url().endsWith('/api/v1/auth/refresh'))
  await page.goto('/admin/users')
  expect((await renewed).status()).toBe(200)
  expect(await (await renewed).json()).toMatchObject({ refresh_token: null })
  await expect(page.getByText('E2E Nurse A').first()).toBeVisible()

  const second = await context.newPage()
  await second.goto('/admin/users')
  await expect(second.getByText('E2E Nurse A').first()).toBeVisible()

  await page.getByRole('button', { name: /^Account:/ }).click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/login/)
  expect((await context.cookies(new URL('/api/v1/auth', page.url()).href)).some(c => c.name === 'hms_refresh')).toBe(false)
  await second.reload()
  await expect(second).toHaveURL(/login/)
})
