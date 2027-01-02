/** HMS-R056: one person asks for a correction, another approves it, and the movements show both. */
import { expect, test, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const backend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../backend')
const seed = () => execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [path.join(backend, 'tests', 'e2e_seed_task7.py'), 'seed_p31_scenario'], {
  cwd: backend, stdio: 'inherit',
  env: { ...process.env, E2E_ENVIRONMENT: 'E2E', E2E_ALLOW_DESTRUCTIVE_RESET: 'true', DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital', SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key' },
})

async function openStock(page: Page, username: string, password: string) {
  await page.context().clearCookies()
  await page.goto('/login')
  await page.evaluate(() => localStorage.clear())
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital/i).fill(username)
  await page.locator('input[type=password]').fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
  await page.goto('/pharmacy/stock')
  await expect(page.getByRole('heading', { name: 'Stock and Movements' })).toBeVisible()
  const place = page.getByLabel('Pharmacy location')
  await expect(page.getByRole('tab', { name: 'Stock' })).toBeVisible()
  if (await place.count()) await place.selectOption({ label: 'E2E P31 Quarantine' })
}

test('a correction of stock needs a second person and shows in the movements', async ({ page }) => {
  seed()
  await openStock(page, 'e2e_pharmacist_task7', 'E2ePharmacist@123')
  await expect(page.getByRole('button', { name: 'Correct batch P31-EXPIRED' })).toHaveCount(0)
  await page.getByRole('button', { name: 'Correct batch P31-DAMAGED' }).click()
  await page.getByLabel('What is wrong?').selectOption('out')
  await page.getByLabel('How many less?').fill('2')
  await page.getByLabel('Reason').fill('Two strips broken')
  await page.getByRole('button', { name: 'Ask for approval' }).click()
  await expect(page.getByText('Sent for approval. The stock has not changed yet.')).toBeVisible()
  await expect(page.getByRole('button', { name: /^Approve/ })).toHaveCount(0)

  await openStock(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.getByRole('tab', { name: 'Corrections' }).click()
  await page.getByRole('button', { name: 'Approve the correction of batch P31-DAMAGED' }).click()
  await page.getByRole('button', { name: 'Approve', exact: true }).click()
  await expect(page.getByText('Approved', { exact: true })).toBeVisible()
  await page.getByRole('tab', { name: 'Movements' }).click()
  const move = page.getByRole('row').filter({ hasText: 'P31-DAMAGED' })
  await expect(move).toContainText('-2')
  await expect(move).toContainText('Two strips broken')
  await expect(move).toContainText('Approved by')
  if (process.env.SHOT) for (const tab of ['Stock', 'Movements', 'Corrections']) { await page.getByRole('tab', { name: tab }).click(); await page.waitForTimeout(500); await page.screenshot({ path: `${process.env.SHOT}/${tab}.png` }) }
})

test('an administrator says who may sell at the retail counter', async ({ page }) => {
  await openStock(page, 'e2e_admin_task7', 'E2eAdmin@123')
  await page.goto('/admin/pharmacy')
  await page.getByRole('button', { name: 'Retail Counter' }).click()
  const box = page.getByRole('checkbox').first()
  await expect(box).toBeVisible()
  const before = await box.isChecked()
  await box.click()
  await expect(box).toBeChecked({ checked: !before })
  if (process.env.SHOT) await page.screenshot({ path: `${process.env.SHOT}/retail.png` })
  await expect(box).toBeEnabled()
  await box.click()
  await expect(box).toBeChecked({ checked: before })
  await expect(page.getByLabel('Controlled medicines: supply for at most (days)')).not.toHaveValue('')
})
