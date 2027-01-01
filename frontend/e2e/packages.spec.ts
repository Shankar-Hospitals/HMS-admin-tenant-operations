import { expect, test, type Page } from '@playwright/test'

/** HMS-R053 (A-31): the admin puts a package together, the desk sells it as one item, and its parts show up as paid. */
const VISIT = 'a5a85a47-7a23-5587-97de-56daaf8b7822'
const stamp = Date.now().toString(36).toUpperCase()
const NAME = `Check-up ${stamp}`

const signIn = async (page: Page, username: string, password: string) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}
const addService = async (page: Page, name: string, kind: string, price: string) => {
  await page.getByRole('button', { name: 'Add a service' }).click()
  await page.getByLabel('Name', { exact: true }).fill(name)
  await page.getByLabel('Code (shown on bills)').fill(`${kind.slice(0, 3)}${stamp}`)
  await page.getByRole('dialog').getByLabel('Kind').selectOption({ label: kind })
  await page.getByRole('button', { name: 'Save and set the price' }).click()
  const prices = page.getByRole('dialog', { name: `Prices of ${name}` })
  await prices.getByLabel('Price before GST (₹)').fill(price)
  await prices.getByRole('button', { name: 'Set the price' }).click()
  await expect(prices.getByText('The price is set.')).toBeVisible()
  await prices.getByRole('button', { name: 'Close' }).click()
}

test.describe.configure({ mode: 'serial' })

test('the admin sets the parts of a package', async ({ page }) => {
  await signIn(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/admin/tariff')
  await addService(page, `ECG ${stamp}`, 'Procedure', '300')
  await addService(page, NAME, 'Package', '1500')
  await page.getByLabel('Find a service').fill(stamp)
  await page.getByRole('button', { name: `Parts of ${NAME}` }).click()
  const parts = page.getByRole('dialog', { name: `Parts of ${NAME}` })
  await expect(parts.getByText(/No parts yet/)).toBeVisible()
  await parts.getByLabel('Add a lab test, a procedure or a doctor').fill(stamp)
  await parts.getByRole('button', { name: `Add ECG ${stamp}` }).click()
  await parts.getByLabel('Or a consultation with any doctor of a department').selectOption({ index: 1 })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/parts.png` })
  await parts.getByRole('button', { name: 'Save the parts' }).click()
  await expect(parts).toHaveCount(0)
})

test('the desk sells it once, and nothing starts before it is paid', async ({ page }) => {
  await signIn(page, 'e2e_receptionist_task7', 'E2eReception@123')
  await page.goto(`/billing?visitId=${VISIT}`)
  await page.getByLabel('Find a service').fill(stamp)
  await page.getByRole('button', { name: `Add ${NAME}` }).click()
  await page.getByRole('button', { name: 'Add charges and go to payment' }).click()
  const sold = page.getByRole('region', { name: 'Check-up packages' })
  await expect(sold.getByText('Nothing of it starts before the bill is paid in full.')).toBeVisible()
  await expect(sold.getByText(`ECG ${stamp}`)).toBeVisible()
  await page.setViewportSize({ width: 390, height: 844 })
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
  if (process.env.SHOT) await sold.screenshot({ path: `${process.env.SHOT}/sold.png` })
})

test('the admin gives a health card its terms', async ({ page }) => {
  await signIn(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/admin/tariff')
  await addService(page, `Card ${stamp}`, 'Health card', '999')
  await page.getByLabel('Find a service').fill(`Card ${stamp}`)
  await page.getByRole('button', { name: `What Card ${stamp} gives` }).click()
  const terms = page.getByRole('dialog')
  for (const [label, value] of [['Valid for (months)', '12'], ['Off consultations (%)', '20'], ['Off lab tests (%)', '10'], ['Free consultations', '1']]) await terms.getByLabel(label).fill(value)
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/card.png` })
  await terms.getByRole('button', { name: /^Save/ }).click()
  await expect(terms).toHaveCount(0)
})

test('the admin sets a consultant\'s share and opens the monthly statement', async ({ page }) => {
  await signIn(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/reports/doctor-share')
  await expect(page.getByText(/^Share of .*before tax/)).toBeVisible()
  await page.getByRole('button', { name: 'Doctors' }).click()
  await page.getByRole('button', { name: /^Change the share of/ }).first().click()
  const share = page.getByRole('dialog')
  await share.getByLabel('Fixed amount a month (₹, 0 for none)').fill('50000')
  await share.getByLabel('After that the hospital keeps').fill('250')
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/terms.png` })
  await share.getByRole('button', { name: 'Save' }).click()
  await expect(share).toHaveCount(0)
  await expect(page.getByText('₹50,000.00 a month, then the hospital keeps ₹250.00 of each consultation').first()).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/rates.png` })
})

test('a doctor opens only the own statement', async ({ page }) => {
  await signIn(page, 'e2e_doctor_task7', 'E2eDoctor@123')
  await page.goto('/reports/doctor-share')
  await expect(page.getByLabel('Month')).toBeVisible()
  await expect(page.getByText(/No share in this month|before tax/).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Doctors' })).toHaveCount(0)
})

test('the admin downloads the file for Tally', async ({ page }) => {
  await signIn(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/reports/tally')
  await expect(page.getByLabel('What patients owe')).toHaveValue('OPD Patients')
  const waiting = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download the file' }).click()
  expect((await waiting).suggestedFilename()).toMatch(/^tally-.*\.xml$/)
  await expect(page.getByText(/The last day in a file is/)).toBeVisible()
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/tally.png`, fullPage: true })
})
