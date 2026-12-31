import { expect, test, type Page } from '@playwright/test'

/** HMS-R044: the admin adds a lab account, which stays off until Razorpay accepts its keys, and chooses who sends refunds. */
const signIn = async (page: Page) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill('e2e_admin_task7')
  await page.getByLabel('Password', { exact: true }).fill('E2eAdmin@123')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

test('a live lab account with keys that were not accepted cannot be enabled', async ({ page }) => {
  await signIn(page)
  await page.goto('/admin/integrations')
  await page.getByLabel('Capability').selectOption('payment')
  await page.getByLabel('Provider', { exact: true }).selectOption({ label: 'Razorpay, lab account' })
  await page.getByLabel('Environment', { exact: true }).selectOption('LIVE')
  await page.getByLabel('Connection Name', { exact: true }).fill('E2E lab account')
  await page.getByLabel('Key ID').fill('rzp_test_not_a_live_key')     // refused before anything is sent to Razorpay
  await page.getByLabel('Key Secret').fill('not-a-real-secret')
  await page.getByLabel('Webhook Secret').fill('not-a-real-secret')
  await page.getByRole('button', { name: 'Save Disabled Connection' }).click()
  await expect(page.getByText('E2E lab account').first()).toBeVisible()
  await page.getByRole('button', { name: 'Test', exact: true }).first().click()
  await expect(page.getByText('The key ID is not a LIVE key')).toBeVisible()
  await page.getByRole('button', { name: 'Enable', exact: true }).first().click()
  await expect(page.getByText(/requires a successful provider connection test/)).toBeVisible()
})
