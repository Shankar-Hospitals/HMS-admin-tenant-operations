/** HMS-R036: a new walk-in patient who knows only their age, from the desk's home page to a token. */
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page } from '@playwright/test'

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

// A hospital with a default branch, as every real one has: tokens need it.
test.beforeAll(() => {
  execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [
    path.join(repoRoot, 'backend', 'tests', 'e2e_seed_task7.py'), 'seed_ra5_scenario',
  ], {
    cwd: path.join(repoRoot, 'backend'),
    env: {
      ...process.env,
      E2E_ENVIRONMENT: 'E2E',
      E2E_ALLOW_DESTRUCTIVE_RESET: 'true',
      DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital',
      SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key',
    },
  })
})

async function login(page: Page) {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill('e2e_receptionist_task7')
  await page.locator('input[type="password"]').fill('E2eReception@123')
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

test('registers and gives a token in 5 clicks, and finds the same person again in one', async ({ page }) => {
  const phone = `9${String(Date.now()).slice(-9)}`
  let clicks = 0
  const click = async (target: Locator) => { clicks += 1; await target.click() }

  await login(page)
  await page.goto('/register-visit')
  await click(page.getByRole('button', { name: /^Walk-In/ }))
  await expect(page.getByLabel('Search Patient')).toBeFocused()
  await page.keyboard.type(phone)
  await click(page.getByRole('button', { name: /register a new patient/i }))

  const form = page.getByRole('dialog', { name: 'Register New Patient' })
  await expect(form.getByLabel('First Name *')).toBeFocused()
  await expect(form.getByLabel('Phone *')).toHaveValue(phone)
  await page.keyboard.type('Walkin')
  await form.getByLabel('Gender *').selectOption('female')        // by keyboard at the desk: Tab, then F
  await form.getByLabel('or Age').fill('34')
  await click(form.getByRole('button', { name: 'Register Patient' }))
  await expect(form).toBeHidden()

  // The one privacy step (notice shown, patient agrees) adds two clicks in a hospital that has published its notice.
  await expect(page.getByRole('combobox', { name: 'Department', exact: true })).toBeFocused()
  await page.getByRole('combobox', { name: 'Department', exact: true }).selectOption({ label: 'E2E General Medicine' })
  const doctor = page.getByLabel('Doctor', { exact: true })
  await expect(doctor).toBeVisible()
  if (!(await doctor.inputValue())) await doctor.selectOption({ index: 1 })
  await click(page.getByRole('button', { name: /review & confirm/i }))
  const issued = page.waitForResponse(r => r.url().endsWith('/api/v1/queue') && r.request().method() === 'POST')
  await click(page.getByRole('button', { name: /issue|collect/i }).last())
  const response = await issued
  expect(response.ok(), await response.text()).toBeTruthy()
  expect(clicks).toBeLessThanOrEqual(5)

  await page.goto('/patients')
  await page.getByRole('button', { name: /new patient/i }).click()
  const again = page.getByRole('dialog', { name: 'Register New Patient' })
  await again.getByLabel('First Name *').fill('Walkin')
  await page.mouse.click(5, 5)                                     // beside the form: nothing is lost
  await page.getByRole('button', { name: 'Keep typing' }).click()
  await again.getByLabel('Phone *').fill(phone)
  await again.getByLabel('Gender *').selectOption('female')
  await again.getByRole('button', { name: 'Register Patient' }).click()
  await expect(again.getByText(/34 y \(est\.\) · Female/)).toBeVisible()
  await again.getByRole('button', { name: /^Use this patient: Walkin/ }).click()
  await expect(page.getByText(/estimated from the age/)).toBeVisible()
})
