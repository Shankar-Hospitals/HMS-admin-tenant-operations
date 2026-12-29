import { test, expect, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { createPageDiagnostics, type PageDiagnosticsCollector } from './support/pageDiagnostics'
import { ensureCashShift } from './support/cashShift'
import { chooseLocation } from './support/pharmacyLocation'

const pharmacist = { username: 'e2e_pharmacist_task7', password: 'E2ePharmacist@123' }
const locationId = '9cb201ea-b1b8-5857-8f7a-764967d21f17'
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

function seedP28() {
  execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [path.join(repoRoot, 'backend', 'tests', 'e2e_seed_task7.py'), 'seed_p28_scenario'], {
    cwd: path.join(repoRoot, 'backend'),
    stdio: 'inherit',
    env: {
      ...process.env,
      DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital',
      SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key',
    },
  })
}

async function login(page: Page) {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill(pharmacist.username)
  await page.locator('input[type="password"]').fill(pharmacist.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(/pharmacy/)
}

test.describe.serial('P28 pharmacy dispensing workflow', () => {
  let diagnostics: PageDiagnosticsCollector

  test.beforeEach(() => seedP28())

  test.beforeEach(async ({ page }) => {
    diagnostics = createPageDiagnostics(page)
  })

  test.afterEach(async ({ page: _page }, testInfo) => {
    await diagnostics.flush(testInfo)
  })

  test('completes FEFO reservation and confirmed dispensing', async ({ page }) => {
    await login(page)
    await ensureCashShift(page)   // A-16: cash billing needs an open shift
    await page.goto('/pharmacy')
    await expect(page.getByText('P28 Patient', { exact: true })).toBeVisible()
    await expect(page.getByText('E2E Dolo', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Dispense' }).click()
    await chooseLocation(page, locationId)
    await page.getByRole('button', { name: 'Start review' }).click()
    // HMS-R013: the pharmacist sees the batches and what will be given before any stock is held.
    await expect(page.getByLabel('Quantity of E2E Dolo to give')).toHaveValue('10')
    await expect(page.getByText(/P28-EARLY/)).toBeVisible()
    await page.getByRole('button', { name: 'Hold stock and continue' }).click()
    await expect(page.getByText(/ready for billing/i)).toBeVisible()

    // Closing the window after stock is reserved must not strand the order.
    await page.getByRole('button', { name: 'Close', exact: true }).click()
    await page.reload()
    await page.getByRole('button', { name: 'Continue', exact: true }).click()
    await expect(page.getByText(/ready for billing/i)).toBeVisible()
    await page.getByRole('button', { name: 'Create invoice' }).click()
    await expect(page.getByText(/invoice paid/i)).toBeVisible()
    await expect(page.getByText(/stock and ledger updated/i)).toBeVisible()

    await page.reload()
    await expect(page.getByText(/dispensed orders today/i)).toBeVisible()

    const snapshot = JSON.parse(execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [path.join(repoRoot, 'backend', 'tests', 'e2e_seed_task7.py'), 'snapshot_p28'], {
      cwd: path.join(repoRoot, 'backend'),
      encoding: 'utf8',
      env: {
        ...process.env,
        DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital',
        SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key',
      },
    }))
    expect(snapshot.state.p28.status).toBe('CONFIRMED')
    expect(snapshot.state.p28.item.prescribed_quantity).toBe('10.000')
    expect(snapshot.state.p28.item.internal_confirmed_quantity).toBe('10.000')
    expect(snapshot.state.p28.item.outside_purchase_quantity).toBe('0.000')
    expect(snapshot.state.p28.allocations.map((row: { batch_number: string; confirmed_dispensed_quantity: string }) => [row.batch_number, row.confirmed_dispensed_quantity])).toEqual([
      ['P28-EARLY', '6.000'],
      ['P28-LATER', '4.000'],
    ])
    expect(snapshot.state.p28.allocations.every((row: { status: string; available_quantity: string; reserved_quantity: string }) => row.status === 'CONSUMED' && row.reserved_quantity === '0.000')).toBeTruthy()
    expect(snapshot.state.p28.allocations.map((row: { batch_number: string; available_quantity: string }) => [row.batch_number, row.available_quantity])).toEqual([
      ['P28-EARLY', '0.000'],
      ['P28-LATER', '16.000'],
    ])
    expect(snapshot.state.p28.ledger_quantities).toEqual(['-6.000', '-4.000'])
    expect(snapshot.state.p28.ledger_quantities.length).toBe(2)
  })

  test('gives part of an order, then closes the rest as bought outside', async ({ page }) => {
    await login(page)
    await ensureCashShift(page)
    await page.goto('/pharmacy')
    await page.getByRole('button', { name: 'Dispense' }).click()
    await chooseLocation(page, locationId)
    await page.getByRole('button', { name: 'Start review' }).click()
    await page.getByLabel('Quantity of E2E Dolo to give').fill('6')
    await expect(page.getByText('4 still owed')).toBeVisible()
    await page.getByRole('button', { name: 'Hold stock and continue' }).click()
    await expect(page.getByText(/ready for billing.*the stock is held until/i)).toBeVisible()
    await page.getByRole('button', { name: 'Create invoice' }).click()
    await expect(page.getByText(/still owed: e2e dolo 4/i)).toBeVisible()
    await page.getByRole('button', { name: 'Close workspace' }).click()

    await expect(page.getByText('Part dispensed')).toBeVisible()
    await page.getByRole('button', { name: 'Give the rest' }).click()
    await page.getByRole('button', { name: 'Start review' }).click()
    await expect(page.getByLabel('Quantity of E2E Dolo to give')).toHaveValue('4')
    await page.getByLabel('Quantity of E2E Dolo to give').fill('0')
    await page.getByRole('button', { name: 'Patient buys the rest of E2E Dolo outside' }).click()
    await page.getByRole('button', { name: 'Hold stock and continue' }).click()
    await expect(page.getByText(/recorded as bought outside/i)).toBeVisible()
    await page.getByRole('button', { name: 'Close workspace' }).click()
    await expect(page.getByText('Part dispensed')).toBeHidden()
    await expect(page.getByText(/dispensed orders today/i)).toBeVisible()
  })

  test('asks for a reason before cancelling an order', async ({ page }) => {
    await login(page)
    await expect(page.getByText('P28 Patient', { exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Cancel', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: /cancel the pharmacy order for p28 patient/i })
    await expect(dialog.getByRole('button', { name: 'Yes, cancel order' })).toBeDisabled()
    await dialog.getByRole('button', { name: 'Keep order' }).click()
    await expect(page.getByText('P28 Patient', { exact: true })).toBeVisible()

    await page.getByRole('button', { name: 'Cancel', exact: true }).click()
    await dialog.getByLabel('Reason').selectOption('Patient will buy outside')
    await dialog.getByRole('button', { name: 'Yes, cancel order' }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByText('P28 Patient', { exact: true })).toBeHidden()
  })
})
