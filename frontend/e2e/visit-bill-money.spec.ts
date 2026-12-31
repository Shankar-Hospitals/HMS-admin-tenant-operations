import { expect, test, type Page } from '@playwright/test'
import { ensureCashShift } from './support/cashShift'

/** HMS-R042: split payment, refund, discount and cancellation on the bill page, with the approvals between two people. */
const VISIT = 'a5a85a47-7a23-5587-97de-56daaf8b7822'

const signIn = async (page: Page, username: string, password: string) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

const api = async (page: Page, method: 'post' | 'get', path: string, data?: object) => {
  const token = await page.evaluate(() => JSON.parse(localStorage.getItem('hospital-auth')!).state.accessToken as string)
  return page.request[method](`/api/v1/billing${path}`, { headers: { Authorization: `Bearer ${token}` }, ...(data && { data }) })
}

/** Other tests leave a bill on this visit, and new charges would join it. Pay and return it, so that the next one is new. */
const settleOldBill = async (page: Page) => {
  const bills = await (await api(page, 'get', `?visit_id=${VISIT}`)).json() as { id: string; source: string; status: string; balance: number }[]
  const old = bills.find(b => b.source === 'visit' && !['cancelled', 'refunded'].includes(b.status))
  if (!old) return
  if (old.balance > 0) expect((await api(page, 'post', `/${old.id}/pay`, { payment_method: 'cash' })).status()).toBe(200)
  const back = await api(page, 'post', `/${old.id}/credit-notes`, { reason: 'left by another test', refund_method: 'cash' })
  expect(back.status(), await back.text()).toBe(201)
}

const makeBill = async (page: Page, lines: { description: string; amount: number }[]) => {
  const response = await api(page, 'post', '', { visit_id: VISIT, line_items: lines })
  expect(response.status(), await response.text()).toBe(201)
  return await response.json() as { id: string; total: number; balance: number; paid_amount: number }
}

test.describe.configure({ mode: 'serial' })

test('a split payment is taken in two ways, and part and then all of it is returned', async ({ page }) => {
  await signIn(page, 'e2e_billing_task7', 'E2eBilling@123')
  await ensureCashShift(page)
  await settleOldBill(page)
  const bill = await makeBill(page, [{ description: 'Dressing', amount: 300 }, { description: 'Injection', amount: 200 }])
  expect(bill).toMatchObject({ total: 500, paid_amount: 0 })
  await page.goto(`/billing?visitId=${VISIT}&invoiceId=${bill.id}`)

  await page.getByLabel('Amount received now (₹)').fill('200')
  await page.getByRole('button', { name: 'Confirm Payment — ₹200.00' }).click()
  await expect(page.getByText('₹200.00 received by Cash.')).toBeVisible()
  await page.getByRole('button', { name: /UPI/ }).click()
  await page.getByRole('button', { name: 'Confirm Payment — ₹300.00' }).click()
  await expect(page.getByRole('heading', { name: 'Payment Received' })).toBeVisible()

  await page.getByRole('button', { name: 'Return money' }).click()
  const dialog = page.getByRole('dialog', { name: 'Return money' })
  await dialog.getByLabel('A part of it').check()
  await dialog.getByLabel('Injection (up to ₹200.00)').fill('50.50')
  await dialog.getByLabel('Give it back by').selectOption('cash')
  await dialog.getByLabel('Why is the money returned?').fill('Smaller dose given')
  await dialog.getByRole('button', { name: 'Return ₹50.50' }).click()
  await expect(page.getByText(/Return ₹50.50 to the patient \(Cash\)\. Credit note CN-/)).toBeVisible()
  await expect(page.getByText('-₹50.50')).toBeVisible()

  await page.getByRole('link', { name: 'Statement of the whole visit' }).click()
  await expect(page.getByRole('heading', { name: 'Statement of the visit' })).toBeVisible()
  await expect(page.getByText('Returned')).toBeVisible()
  await page.goto(`/billing?visitId=${VISIT}&invoiceId=${bill.id}`)

  await page.getByRole('button', { name: 'Return money' }).click()
  await dialog.getByLabel('Why is the money returned?').fill('Visit not needed')
  await dialog.getByRole('button', { name: 'Return ₹449.50' }).click()
  await expect(page.getByText('₹500.00 was returned to the patient.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Return money' })).toHaveCount(0)
})

test('a discount above the limit and a cancellation wait for a hospital admin', async ({ page, browser }) => {
  await signIn(page, 'e2e_billing_task7', 'E2eBilling@123')
  await ensureCashShift(page)
  await settleOldBill(page)
  const bill = await makeBill(page, [{ description: 'Dressing', amount: 100 }])
  await page.goto(`/billing?visitId=${VISIT}&invoiceId=${bill.id}`)
  await page.getByRole('button', { name: 'Give a discount' }).click()
  const discount = page.getByRole('dialog', { name: 'Give a discount' })
  await discount.getByLabel('Discount (₹)').fill('40')
  await discount.getByLabel('Why is the discount given?').fill('Staff family')
  await discount.getByRole('button', { name: 'Give discount' }).click()
  await expect(page.getByText(/A discount of ₹40.00 is waiting for approval/)).toBeVisible()

  const context = await browser.newContext()
  const admin = await context.newPage()
  try {
    await signIn(admin, 'e2e_admin_task7', 'E2eAdmin@123')
    const approve = async (what: string) => {
      await admin.goto('/billing/approvals')
      const request = admin.getByRole('listitem').filter({ hasText: what })
      await expect(request.getByRole('link', { name: 'Open the bill' })).toBeVisible()
      await request.getByRole('button', { name: 'Approve' }).click()
      await expect(request).toHaveCount(0)
    }
    await approve('Staff family')
    await page.reload()
    await expect(page.getByRole('button', { name: 'Confirm Payment — ₹60.00' })).toBeVisible()

    await page.getByRole('button', { name: 'Cancel bill' }).click()
    const cancel = page.getByRole('dialog', { name: 'Cancel this bill?' })
    await cancel.getByLabel('Why is the bill cancelled?').fill('Made for the wrong visit')
    await cancel.getByRole('button', { name: 'Ask to cancel' }).click()
    await expect(page.getByText(/Cancelling this bill is waiting for approval/)).toBeVisible()
    await approve('Made for the wrong visit')
    await page.reload()
    await expect(page.getByText(/This bill was cancelled/)).toBeVisible()
  } finally {
    await context.close()
  }
})

test('the desk takes money but cannot return it or cancel a bill', async ({ page, browser }) => {
  const context = await browser.newContext()
  const billing = await context.newPage()
  await signIn(billing, 'e2e_billing_task7', 'E2eBilling@123')
  const bill = await makeBill(billing, [{ description: 'Dressing', amount: 100 }])
  await context.close()
  await signIn(page, 'e2e_receptionist_task7', 'E2eReception@123')
  await page.goto(`/billing?visitId=${VISIT}&invoiceId=${bill.id}`)
  await expect(page.getByRole('button', { name: 'Give a discount' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel bill' })).toHaveCount(0)
  expect((await api(page, 'post', `/${bill.id}/cancel`, { reason: 'role check' })).status()).toBe(403)
  expect((await api(page, 'post', `/${bill.id}/credit-notes`, { reason: 'role check' })).status()).toBe(403)
})
