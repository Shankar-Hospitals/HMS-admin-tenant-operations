import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

/**
 * HMS-R033: the home page of each role and the main forms have no WCAG A or AA fault that axe can find
 * (contrast, missing names, wrong roles), and the desk can be worked without a mouse.
 */
const visitId = 'a5a85a47-7a23-5587-97de-56daaf8b7822'

async function login(page: Page, username: string, password: string) {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.goto('/login')
  await page.getByLabel(/username/i).fill(username)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

async function noFaults(page: Page, where: string) {
  await page.waitForLoadState('networkidle')
  // Colour changes fade in; axe would measure a colour half-way.
  await page.addStyleTag({ content: '*,*::before,*::after{transition:none!important;animation:none!important}' })
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  expect.soft(violations.flatMap(v => v.nodes.map(n => `${v.id}: ${n.html.slice(0, 160)} ${n.any[0]?.message ?? ''}`)), where).toEqual([])
}

test('login page and reception', async ({ page }) => {
  await page.goto('/login')
  await noFaults(page, 'login')
  await login(page, 'e2e_receptionist_task7', 'E2eReception@123')
  await noFaults(page, 'reception home')
  for (const path of ['/register-visit', '/patients', '/queue', '/appointments']) {
    await page.goto(path)
    await noFaults(page, path)
  }
  await page.getByRole('button', { name: /book appointment/i }).click()
  await noFaults(page, 'book an appointment')
  await page.goto('/queue')
  await page.getByRole('button', { name: 'Issue Token' }).click()
  await noFaults(page, 'issue a token')
  await page.getByLabel('Search Patient').fill('Nobody by this name')
  await page.getByRole('button', { name: /register a new patient/i }).click()
  await noFaults(page, 'register a patient')
})

test('nurse, with a patient open', async ({ page }) => {
  await page.route(/\/api\/v1\/visits\?.*status=WAITING_FOR_NURSE/, route => route.fulfill({ json: [{
    id: visitId, patient_id: '783e54cc-84ae-5cff-aeb0-335dbe8d2171', patient_name: 'Testpatient One', uhid: 'TEST-000001',
    token_no: 4, status: 'IN_PRE_VITAL', priority: 'urgent', visit_date: '2026-01-01', created_at: '2026-01-01T04:30:00Z',
  }] }))
  await login(page, 'e2e_nurse_task7', 'E2eNurse@123')
  await page.goto('/nurse/vitals')
  await noFaults(page, 'nurse home')
  await page.getByText('Testpatient One').first().click()
  await expect(page.getByLabel(/chief complaint/i)).toBeVisible()
  await noFaults(page, 'vitals form')
})

test('doctor, with a consultation and a prescription open', async ({ page }) => {
  await login(page, 'e2e_doctor_task7', 'E2eDoctor@123')
  for (const path of ['/doctor/consultation', `/doctor/consultation/${visitId}`, '/doctor/lab-results', '/doctor/opinions']) {
    await page.goto(path)
    await noFaults(page, path)
  }
  await page.goto(`/doctor/prescription/${visitId}`)
  await page.getByRole('button', { name: 'Add Medicine' }).click()
  await noFaults(page, 'prescription with a medicine')
})

for (const [role, username, password, paths] of [
  ['pharmacist', 'e2e_pharmacist_task7', 'E2ePharmacist@123', ['/pharmacy', '/pharmacy/otc', '/pharmacy/dashboard']],
  ['lab', 'e2e_lab_task7', 'E2eLab@123', ['/lab']],
  ['billing', 'e2e_billing_task7', 'E2eBilling@123', ['/billing', '/billing/approvals', '/cash-shift']],
  ['hospital admin', 'e2e_admin_task7', 'E2eAdmin@123', ['/dashboard', '/admin/users', '/admin/doctors', '/admin/setup', '/admin/branding', '/billing/discount-limits', '/admin/tariff']],
  ['super admin', 'e2e_super_admin_task7', 'E2eSuperAdmin@123', ['/super/hospitals']],
] as const) {
  test(`${role} home pages`, async ({ page }) => {
    await login(page, username, password)
    for (const path of paths) {
      await page.goto(path)
      await noFaults(page, path)
    }
  })
}

test('the desk can be worked with the keyboard alone', async ({ page }) => {
  const reach = async (name: RegExp) => {
    for (let i = 0; i < 80; i++) {
      await page.keyboard.press('Tab')
      const at = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement
        if (el === document.body) return ''
        return el.getAttribute('aria-label') || el.textContent || ''
      })
      if (name.test(at)) return
    }
    throw new Error(`Tab never reached ${name}`)
  }
  await page.goto('/login')
  await page.getByLabel(/username/i).focus()
  await page.keyboard.type('e2e_receptionist_task7')
  await page.keyboard.press('Tab')
  await page.keyboard.type('E2eReception@123')
  await page.keyboard.press('Enter')
  await expect(page).not.toHaveURL(/login/)

  await page.goto('/queue')
  await expect(page.getByRole('button', { name: 'Issue Token' })).toBeVisible()
  await reach(/^Issue Token$/)
  await page.keyboard.press('Enter')
  await expect(page.getByLabel(/^priority$/i)).toBeVisible()
  await reach(/^Cancel$/)
  await page.keyboard.press('Enter')
  await expect(page.getByLabel(/^priority$/i)).toHaveCount(0)

  await reach(/^E?Account:/)
  await page.keyboard.press('Enter')
  await reach(/^Sign out$/)
  await page.keyboard.press('Enter')
  await expect(page).toHaveURL(/login/)
})
