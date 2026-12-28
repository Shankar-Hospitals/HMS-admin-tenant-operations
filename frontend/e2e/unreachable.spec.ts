/** HMS-R010: with the API stopped, a screen says so instead of looking empty, and recovers when the API is back. */
import { test, expect } from '@playwright/test'

test('a worklist says that HMS cannot be reached, and loads on "Try again"', async ({ page }) => {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill('e2e_admin_task7')
  await page.locator('input[type="password"]').fill('E2eAdmin@123')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(/dashboard/)

  await page.route('**/api/v1/**', route => route.abort('connectionrefused'))
  await page.getByRole('button', { name: 'Billing & Finance' }).click()
  await page.getByRole('link', { name: 'Billing & Payments' }).click()
  await expect(page.getByText(/HMS cannot be reached/).first()).toBeVisible()
  await expect(page.getByText(/This list could not be loaded/).first()).toBeVisible()
  await expect(page.getByText('No unpaid bills.')).toHaveCount(0)

  await page.unroute('**/api/v1/**')
  await page.getByRole('button', { name: 'Try again' }).first().click()
  await expect(page.getByText(/HMS cannot be reached/)).toHaveCount(0)
})
