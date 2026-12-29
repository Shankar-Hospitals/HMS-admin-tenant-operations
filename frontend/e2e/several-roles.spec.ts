import { expect, test, type Page } from '@playwright/test'

/** HMS-R069: the hospital admin gives the receptionist the billing role; one sign-in then opens both, until it is taken away. */
const signIn = async (page: Page, username: string, password: string) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
}

const setBilling = async (page: Page, on: boolean) => {
  await page.goto('/admin/users')
  const row = page.getByRole('row', { name: /e2e_receptionist_task7/ })
  await row.getByTitle('Edit').click()
  const dialog = page.getByRole('dialog', { name: 'Edit Staff Member' })
  await dialog.getByLabel('Billing Officer').setChecked(on)
  await dialog.getByRole('button', { name: /^Save/ }).click()
  await expect(dialog).toBeHidden()
  await expect(row).toContainText(on ? 'Receptionist, Billing Officer' : 'Receptionist')
}

test('a receptionist with the billing role opens the pages of both, and loses them at once', async ({ page: admin, browser }) => {
  await signIn(admin, 'e2e_admin_task7', 'E2eAdmin@123')
  await expect(admin).toHaveURL('/dashboard')
  await setBilling(admin, true)
  const context = await browser.newContext()
  const desk = await context.newPage()
  try {
    await signIn(desk, 'e2e_receptionist_task7', 'E2eReception@123')
    await expect(desk).toHaveURL('/queue')                                  // still starts on the main role's page
    await expect(desk.getByText('Receptionist, Billing Officer')).toBeVisible()
    await desk.goto('/billing/approvals')
    await expect(desk).toHaveURL('/billing/approvals')
    await expect(desk.getByRole('heading', { name: /approvals/i })).toBeVisible()
    await desk.goto('/register-visit')
    await expect(desk).toHaveURL('/register-visit')

    const token = await desk.evaluate(() => JSON.parse(localStorage.getItem('hospital-auth')!).state.accessToken as string)
    const refund = () => desk.request.post('/api/v1/billing/00000000-0000-4000-8000-000000000000/credit-notes',
      { headers: { Authorization: `Bearer ${token}` }, data: { reason: 'role check' } })
    expect((await refund()).status()).toBe(404)                             // allowed; there is no such bill
    await setBilling(admin, false)
    expect((await refund()).status()).toBe(403)
  } finally {
    await setBilling(admin, false)
    await context.close()
  }
})

test('a wrong password is said as such, not as an ended session', async ({ page }) => {
  await signIn(page, 'e2e_receptionist_task7', 'not-the-password')
  await expect(page.getByText(/invalid|incorrect|wrong/i)).toBeVisible()
  await expect(page.getByText(/session expired/i)).toHaveCount(0)
})
