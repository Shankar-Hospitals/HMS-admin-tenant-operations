import { expect, test, type Page } from '@playwright/test'

/** HMS-R043: the admin sets a price, the desk bills from the list, and only billing may type a charge. */
const VISIT = 'a5a85a47-7a23-5587-97de-56daaf8b7822'
const stamp = Date.now().toString(36).toUpperCase()
const NAME = `Dressing ${stamp}`

const signIn = async (page: Page, username: string, password: string) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

test.describe.configure({ mode: 'serial' })

test('the admin adds a service, prices it from today and plans the next price', async ({ page }) => {
  await signIn(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/admin/tariff')
  await page.getByRole('button', { name: 'Add a service' }).click()
  await page.getByLabel('Name', { exact: true }).fill(NAME)
  await page.getByLabel('Code (shown on bills)').fill(`D${stamp}`)
  await page.getByLabel('GST (%)').fill('18')
  await page.getByRole('button', { name: 'Save and set the price' }).click()
  const prices = page.getByRole('dialog', { name: `Prices of ${NAME}` })
  await prices.getByLabel('Price before GST (₹)').fill('200')
  await prices.getByRole('button', { name: 'Set the price' }).click()
  await expect(prices.getByRole('row', { name: /₹200.00.*In force/ })).toBeVisible()
  await prices.getByLabel('Price before GST (₹)').fill('250')      // from tomorrow by default
  await prices.getByRole('button', { name: 'Set the price' }).click()
  await expect(prices.getByRole('row', { name: /₹250.00.*Starts later/ })).toBeVisible()
  await prices.getByRole('button', { name: 'Close' }).click()
  await page.getByLabel('Find a service').fill(stamp)
  await expect(page.getByRole('row', { name: new RegExp(`${NAME}.*₹200.00`) })).toBeVisible()
})

test('the desk bills it at today\'s price with GST and its code, and cannot type a charge', async ({ page }) => {
  await signIn(page, 'e2e_receptionist_task7', 'E2eReception@123')
  await page.goto(`/billing?visitId=${VISIT}`)
  await page.getByLabel('Find a service').fill(stamp)
  await page.getByRole('button', { name: `Add ${NAME}` }).click()
  await expect(page.getByRole('button', { name: /Type a charge/ })).toHaveCount(0)
  await page.getByRole('button', { name: 'Add charges and go to payment' }).click()
  await expect(page.getByText(`${NAME} (D${stamp})`)).toBeVisible()
  await page.getByRole('link', { name: 'Statement of the whole visit' }).click()
  await expect(page.getByRole('row', { name: new RegExp(`${NAME}.*₹200.00.*18%.*₹236.00`) })).toBeVisible()
})

test('billing may type a charge', async ({ page }) => {
  await signIn(page, 'e2e_billing_task7', 'E2eBilling@123')
  await page.goto(`/billing?visitId=${VISIT}`)
  await page.getByRole('button', { name: /Type a charge/ }).click()
  await page.getByLabel(/^Charge, line/).last().fill(`Ambulance ${stamp}`)
  await page.getByLabel(/^Amount, line/).last().fill('300')
  await page.getByRole('button', { name: 'Add charges and go to payment' }).click()
  await expect(page.getByText(`Ambulance ${stamp}`)).toBeVisible()
})
