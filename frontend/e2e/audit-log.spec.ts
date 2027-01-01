import { expect, test, type Page } from '@playwright/test'

/** HMS-R046: the admin creates an auditor, who starts on the audit log, reads what the admin did and is refused the rest. */
const signIn = async (page: Page, username: string, password: string) => {
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
}
const FIRST = 'E2eFirst@123'
const bearer = async (page: Page) => ({
  Authorization: `Bearer ${await page.evaluate(() => JSON.parse(localStorage.getItem('hospital-auth')!).state.accessToken as string)}`,
})

test('an auditor reads who created them, and nobody but the admin and the auditor may look', async ({ page: admin, browser }) => {
  await signIn(admin, 'e2e_admin_task7', 'E2eAdmin@123')
  await expect(admin).toHaveURL('/dashboard')
  const headers = await bearer(admin)
  const phone = `+919${String(Date.now()).slice(-9)}`
  const created = await admin.request.post('/api/v1/users', {
    headers, data: { full_name: 'E2E Auditor', phone, role: 'auditor', gender: 'female', send_via: 'none', password: FIRST } })
  expect(created.status()).toBe(201)
  const user = await created.json() as { id: string; username: string }

  const context = await browser.newContext()
  const page = await context.newPage()
  try {
    // The temporary password has to be changed before anything else opens.
    const login = await page.request.post('/api/v1/auth/login', { data: { login_id: user.username, password: FIRST } })
    const first = { Authorization: `Bearer ${(await login.json()).access_token}` }
    const changed = await page.request.post('/api/v1/auth/change-password', { headers: first,
      data: { current_password: FIRST, new_password: 'E2eAuditor@123' } })
    expect(changed.ok()).toBeTruthy()

    await signIn(page, user.username, 'E2eAuditor@123')
    await expect(page).toHaveURL('/admin/audit-log')
    await page.getByLabel('Record').selectOption('user')
    await page.getByRole('button', { name: 'Search' }).click()
    await expect(page.getByRole('table', { name: 'Audit log' }).getByRole('row').nth(1)).toContainText('Create')
    await page.getByLabel('Patient UHID').fill('NOBODY-1')
    await page.getByRole('button', { name: 'Search' }).click()
    await expect(page.getByRole('alert')).toHaveText('No patient has this UHID.')

    const own = await bearer(page)
    expect((await page.request.get('/api/v1/patients', { headers: own })).status()).toBe(403)
    const looks = await admin.request.get('/api/v1/audit-logs', { headers, params: { user_id: user.id, resource_type: 'audit_log' } })
    expect((await looks.json()).length).toBeGreaterThanOrEqual(2)
  } finally {
    await admin.request.patch(`/api/v1/users/${user.id}`, { headers, data: { is_active: false } })
    await context.close()
  }

  const desk = await admin.request.post('/api/v1/auth/login', { data: { login_id: 'e2e_receptionist_task7', password: 'E2eReception@123' } })
  const refused = await admin.request.get('/api/v1/audit-logs', { headers: { Authorization: `Bearer ${(await desk.json()).access_token}` } })
  expect(refused.status()).toBe(403)
})
