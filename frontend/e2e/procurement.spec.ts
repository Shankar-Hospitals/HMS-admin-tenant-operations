import { test, expect, type Page } from '@playwright/test'
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const admin = {
  username: 'e2e_admin_task7',
  password: 'E2eAdmin@123',
}

const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')
const basePharmacyLocationId = '9cb201ea-b1b8-5857-8f7a-764967d21f17'

// Created by seed_p33_scenario.
const storeManager = { username: 'e2e_store_manager_task7', password: 'E2eManager@123' }

function resetFixture(command = 'reset_procurement_scenario') {
  execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [
    path.join(repoRoot, 'backend', 'tests', 'e2e_seed_task7.py'),
    command,
  ], {
    cwd: path.join(repoRoot, 'backend'),
    stdio: 'inherit',
    env: {
      ...process.env,
      DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital',
      SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key',
    },
  })
}

async function login(page: Page, user = admin, landing = /dashboard/) {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill(user.username)
  await page.locator('input[type="password"]').fill(user.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(landing)
}

async function selectBasePharmacyLocation(page: Page) {
  const locationSelect = page.getByLabel('Pharmacy location')
  await expect(locationSelect.locator(`option[value="${basePharmacyLocationId}"]`)).toHaveCount(1)
  await locationSelect.selectOption(basePharmacyLocationId)
  await expect(locationSelect).toHaveValue(basePharmacyLocationId)
}

test.describe('P26.14 procurement workflows', () => {
  test.beforeEach(() => resetFixture())

  test('hospital admin can view the seeded purchase order and create a GRN batch receipt', async ({ page }) => {
    await login(page)
    await page.goto('/admin/pharmacy/purchase-orders')
    await expect(page.getByRole('heading', { name: 'Purchase Orders' })).toBeVisible()
    await expect(page.getByText(/E2E-PO-0001/)).toBeVisible()
    await expect(page.getByText(/E2E-PO-0001[\s\S]*Sent to supplier/)).toBeVisible()

    await page.goto('/admin/pharmacy/goods-receipts')
    await expect(page.getByRole('heading', { name: 'Goods Receipts' })).toBeVisible()
    await page.getByLabel(/sent purchase order/i).selectOption({ label: 'E2E-PO-0001 · Sent to supplier' })
    await selectBasePharmacyLocation(page)
    await expect(page.getByRole('button', { name: /create draft grn/i })).toBeEnabled()
    await page.getByRole('button', { name: /create draft grn/i }).click()
    await expect(page.getByRole('heading', { name: 'Add received batch' })).toBeVisible()

    await page.getByLabel('Purchase order item').selectOption({ label: 'E2E-DOLO-500 · E2E Dolo 500 · ordered 10.000' })
    await page.getByPlaceholder(/received qty/i).fill('10')
    await page.getByPlaceholder(/free qty/i).fill('0')
    await page.getByPlaceholder(/batch number/i).fill('E2E-BATCH-001')
    await page.getByLabel(/expires/i).fill('2027-12-31')
    const receiveResponse = page.waitForResponse(response => response.url().includes('/api/v1/pharmacy/grn/') && response.url().endsWith('/items') && response.request().method() === 'POST')
    await page.getByRole('button', { name: /record batch/i }).click()
    const received = await receiveResponse
    expect(received.ok(), await received.text()).toBeTruthy()
    await expect(page.getByText(/E2E-BATCH-001.*2027-12-31/)).toBeVisible()

    const finalizeResponse = page.waitForResponse(response => response.url().includes('/api/v1/pharmacy/grn/') && response.url().endsWith('/finalize') && response.request().method() === 'POST')
    await page.getByRole('button', { name: /^finalize$/i }).click()
    const finalized = await finalizeResponse
    expect(finalized.ok(), await finalized.text()).toBeTruthy()
  })

  test('expired batches are rejected by the receiving API', async ({ page }) => {
    await login(page)
    await page.goto('/admin/pharmacy/goods-receipts')
    await page.getByLabel(/sent purchase order/i).selectOption({ label: 'E2E-PO-0001 · Sent to supplier' })
    await selectBasePharmacyLocation(page)
    await expect(page.getByRole('button', { name: /create draft grn/i })).toBeEnabled()
    await page.getByRole('button', { name: /create draft grn/i }).click()
    await page.getByLabel('Purchase order item').selectOption({ label: 'E2E-DOLO-500 · E2E Dolo 500 · ordered 10.000' })
    await page.getByPlaceholder(/received qty/i).fill('1')
    await page.getByPlaceholder(/batch number/i).fill('E2E-EXPIRED-001')
    await page.getByLabel(/expires/i).fill('2020-01-01')
    const responsePromise = page.waitForResponse(response => response.url().includes('/api/v1/pharmacy/grn/') && response.url().endsWith('/items') && response.request().method() === 'POST')
    await page.getByRole('button', { name: /record batch/i }).click()
    const response = await responsePromise
    expect(response.status()).toBe(422)
  })

  test('a store manager raises and submits an order but cannot approve it (HMS-R022)', async ({ page }) => {
    resetFixture('seed_p33_scenario')
    await login(page, storeManager, /pharmacy\/dashboard\?view=alerts/)
    await expect(page.getByRole('heading', { name: 'Operational alerts' })).toBeVisible()
    await page.goto('/admin/pharmacy/purchase-orders')
    await page.getByLabel('Find a medicine').fill('dolo')
    const product = page.getByLabel('Product')
    await expect(product.getByRole('option', { name: /E2E-DOLO-500/ })).toHaveCount(1)
    await product.selectOption({ label: 'E2E-DOLO-500 · E2E Dolo 500' })
    const supplier = page.getByLabel('Supplier')
    await expect(supplier.getByRole('option')).not.toHaveCount(1)
    await supplier.selectOption({ index: 1 })
    await page.getByPlaceholder('Qty').fill('10')
    await page.getByPlaceholder('Price').fill('2.50')
    await page.getByRole('button', { name: 'Add item' }).click()
    const createResponse = page.waitForResponse(r => r.url().endsWith('/pharmacy/purchase-orders') && r.request().method() === 'POST')
    await page.getByRole('button', { name: 'Create draft PO' }).click()
    const created = await createResponse
    expect(created.status(), await created.text()).toBe(201)
    const order = await created.json()

    const submitResponse = page.waitForResponse(r => r.url().endsWith(`/${order.id}/submit`))
    await page.getByRole('button', { name: 'Submit', exact: true }).first().click()
    expect((await submitResponse).ok()).toBeTruthy()
    await expect(page.locator('span', { hasText: /^Waiting for approval$/ }).first()).toBeVisible()
    await expect(page.getByRole('button', { name: 'Approve' })).toHaveCount(0)
    const token = await (await submitResponse).request().headerValue('authorization')
    const refused = await page.request.post(created.url() + `/${order.id}/approve`, { headers: { authorization: token ?? '' } })
    expect(refused.status()).toBe(403)
  })
})
