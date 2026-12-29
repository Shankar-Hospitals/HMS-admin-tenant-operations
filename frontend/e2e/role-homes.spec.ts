import { expect, test } from '@playwright/test'

/** HMS-R038: signing in, and opening "/" later, takes each role to its own work. */
for (const [role, username, password, path] of [
  ['reception', 'e2e_receptionist_task7', 'E2eReception@123', '/queue'],
  ['doctor', 'e2e_doctor_task7', 'E2eDoctor@123', '/doctor/consultation'],
  ['pharmacist', 'e2e_pharmacist_task7', 'E2ePharmacist@123', '/pharmacy'],
  ['lab', 'e2e_lab_task7', 'E2eLab@123', '/lab'],
  ['billing', 'e2e_billing_task7', 'E2eBilling@123', '/billing'],
  ['store manager', 'e2e_store_manager_task7', 'E2eManager@123', '/pharmacy/dashboard?view=alerts'],
  ['hospital admin', 'e2e_admin_task7', 'E2eAdmin@123', '/dashboard'],
  ['super admin', 'e2e_super_admin_task7', 'E2eSuperAdmin@123', '/super/hospitals'],
] as const) {
  test(`${role} starts on ${path}`, async ({ page }) => {
    await page.goto('/login')
    await page.getByLabel(/username/i).fill(username)
    await page.getByLabel('Password', { exact: true }).fill(password)
    await page.getByRole('button', { name: /sign in/i }).click()
    const at = (url: URL) => url.pathname + url.search === path
    await expect(page).toHaveURL(at)
    await page.goto('/')
    await expect(page).toHaveURL(at)
    if (role === 'store manager') await expect(page.getByRole('heading', { name: 'Operational alerts' })).toBeVisible()
  })
}
