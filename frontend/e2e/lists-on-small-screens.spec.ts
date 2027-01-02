import { expect, test, type Page } from '@playwright/test'
import { unreachableControls } from './support/reachable'

/** HMS-R032: every row action can be reached on a phone, a tablet, a small laptop and a desk screen. */
const sizes = [{ width: 390, height: 844 }, { width: 820, height: 1180 }, { width: 1024, height: 768 }, { width: 1366, height: 768 }]

async function login(page: Page, username: string, password: string) {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill(username)
  await page.locator('input[type="password"]').fill(password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).not.toHaveURL(/login/)
}

/** The list is answered by the test, so long names and every status are there whatever ran before. */
const answer = (page: Page, path: RegExp, body: unknown) =>
  page.route(path, route => route.request().method() === 'GET' ? route.fulfill({ json: body }) : route.continue())

const token = (n: number) => ({
  id: `00000000-0000-4000-8000-00000000000${n}`, patient_id: `00000000-0000-4000-8000-00000000010${n}`,
  visit_id: `00000000-0000-4000-8000-00000000020${n}`, token_no: n, queue_type: 'consultation', status: 'checked_in',
  priority: n === 2 ? 'emergency' : 'normal', issued_at: new Date().toISOString(),
  patient_name: `Testpatient Longfirstname Longlastname ${n}`, patient_phone: '+910000000000',
  department_name: 'General Medicine and Diabetology', doctor_name: 'Dr. Testdoctor Longfirstname Longlastname',
})

const appointment = (n: number, status: string) => ({
  id: `00000000-0000-4000-8000-00000000030${n}`, patient_id: `00000000-0000-4000-8000-00000000010${n}`,
  doctor_id: `00000000-0000-4000-8000-00000000040${n}`, slot_time: '2020-01-01T04:30:00Z', type: 'consultation', status,
  patient_name: `Testpatient Longfirstname Longlastname ${n}`, patient_uhid: `TEST-00000${n}`,
  doctor_name: 'Testdoctor Longfirstname Longlastname', notes: 'Needs a wheelchair at the entrance',
})

test('reception reaches every queue and appointment action at four sizes', async ({ page }) => {
  await answer(page, /\/api\/v1\/queue(\?|$)/, [token(1), token(2)])
  await answer(page, /\/api\/v1\/appointments(\?|$)/, [appointment(1, 'scheduled'), appointment(2, 'no_show')])
  await login(page, 'e2e_receptionist_task7', 'E2eReception@123')

  await page.goto('/queue')
  for (const size of sizes) {
    await page.setViewportSize(size)
    for (const name of ['Edit token 1', 'Cancel visit, token 2']) {
      const button = page.getByRole('button', { name })
      await button.scrollIntoViewIfNeeded()
      await expect(button).toBeInViewport({ ratio: 1 })
      await button.click({ trial: true })
    }
    expect(await unreachableControls(page), `queue at ${size.width}`).toEqual([])
  }

  await page.goto('/appointments')
  for (const size of sizes) {
    await page.setViewportSize(size)
    for (const name of ['Check In', 'Reschedule', 'Cancel', 'No-show']) {
      const button = page.getByRole('button', { name, exact: true })
      await button.scrollIntoViewIfNeeded()
      await expect(button).toBeInViewport({ ratio: 1 })
      await button.click({ trial: true })
    }
    expect(await unreachableControls(page), `appointments at ${size.width}`).toEqual([])
  }
})

test('every other list keeps its controls in reach on a phone and a tablet', async ({ page }) => {
  await login(page, 'e2e_admin_task7', 'E2eAdmin@123')
  for (const path of ['/dashboard', '/patients', '/admin/users', '/admin/doctors', '/admin/doctors/schedules', '/admin/pharmacy', '/pharmacy/stock', '/indent', '/reports/mis', '/reports/doctor-share', '/reports/tally', '/reports/feedback', '/admin/audit-log']) {
    await page.goto(path)
    await expect(page.locator('main h1, main h2').first()).toBeVisible()
    for (const size of sizes.slice(0, 2)) {
      await page.setViewportSize(size)
    expect(await unreachableControls(page), `${path} at ${size.width}`).toEqual([])
    }
  }
})
