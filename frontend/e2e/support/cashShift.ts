import { expect, type APIRequestContext, type Page } from '@playwright/test'

/**
 * A-16: counter payments need the collecting user's cash shift to be open.
 * Opens one through the Cash Shift page unless the user already has one.
 */
export async function ensureCashShift(page: Page) {
  await page.goto('/cash-shift')
  const open = page.getByRole('button', { name: 'Open shift' })
  const close = page.getByRole('button', { name: 'Close shift' })
  await expect(open.or(close)).toBeVisible()
  if (await open.isVisible()) {
    await open.click()
    await expect(close).toBeVisible()
  }
}

/** API variant: 201 opens a shift, 409 means the user already has one open. */
export async function ensureCashShiftApi(request: APIRequestContext, headers: Record<string, string>) {
  const response = await request.post('/api/v1/cash-shifts/open', { headers, data: { opening_float: '0' } })
  expect([201, 409], await response.text()).toContain(response.status())
}
