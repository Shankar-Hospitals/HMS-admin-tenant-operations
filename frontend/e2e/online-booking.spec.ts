import AxeBuilder from '@axe-core/playwright'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Page } from '@playwright/test'
import { runPythonFixture } from './support/pythonFixture'

/**
 * HMS-R047: the admin opens online booking; a new patient books on a phone with a code, sees the appointment, moves it from
 * the link in a message and cancels it; the front desk sees each step.
 */
const backend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../backend')
const helper = (command: string, value: string) => runPythonFixture([path.join(backend, 'tests', 'e2e_seed_task7.py'), command, value], {
  cwd: backend, encoding: 'utf8',
  env: { ...process.env, E2E_ENVIRONMENT: 'E2E', E2E_ALLOW_DESTRUCTIVE_RESET: 'true', SECRET_KEY: process.env.SECRET_KEY ?? 'test-secret-key',
    DATABASE_URL: process.env.E2E_DATABASE_URL ?? 'postgresql+asyncpg://hospital_user:hospital_pass@localhost:5433/hospital' },
}).trim().split('\n').pop()!

async function fits(page: Page, where: string) {
  await page.waitForLoadState('networkidle')
  expect.soft(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), `${where}: sideways`).toBeLessThanOrEqual(0)
  const { violations } = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  expect.soft(violations.flatMap(v => v.nodes.map(n => `${v.id}: ${n.html.slice(0, 160)} ${n.any[0]?.message ?? ''}`)), where).toEqual([])
}

test('a patient books on a phone, moves it from the message link and cancels', async ({ page: admin, browser }) => {
  test.setTimeout(120_000)
  await admin.goto('/login')
  await admin.getByLabel(/username/i).fill('e2e_admin_task7')
  await admin.getByLabel('Password', { exact: true }).fill('E2eAdmin@123')
  await admin.getByRole('button', { name: /sign in/i }).click()
  await expect(admin).toHaveURL('/dashboard')
  const headers = { Authorization: `Bearer ${await admin.evaluate(() => JSON.parse(localStorage.getItem('hospital-auth')!).state.accessToken as string)}` }
  const list = async (day: string) => await (await admin.request.get('/api/v1/appointments', { headers, params: { date: day } })).json() as
    { id: string; status: string; channel: string; patient_name: string; slot_time: string }[]

  // One day, eight days from now, in the hospital's calendar (the browser runs in its time zone).
  const day = await admin.evaluate(() => { const d = new Date(); d.setDate(d.getDate() + 8); return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-') })
  const doctor = (await (await admin.request.get('/api/v1/doctors', { headers })).json() as { id: string; full_name: string }[]).find(d => d.full_name === 'E2E Doctor')!
  const schedule = await admin.request.post('/api/v1/doctor-schedules', { headers, data: {
    doctor_id: doctor.id, weekday: (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7, start_time: '15:00', end_time: '17:00',
    slot_duration_minutes: 30, capacity: 1, effective_from: day, effective_to: day } })
  expect(schedule.status(), await schedule.text()).toBe(201)

  const phone = await browser.newContext({ viewport: { width: 390, height: 844 } })
  const page = await phone.newPage()
  try {
    await admin.goto('/admin/branding')
    const card = admin.getByRole('region', { name: 'Online booking' })
    await card.getByLabel(/patients may book/i).check()
    await expect(card.getByText(/no live sms account/i)).toBeVisible()
    await card.getByRole('button', { name: 'Save' }).click()
    const address = (await card.getByRole('link').getAttribute('href'))!

    await page.goto(address)
    await expect(page.getByRole('article', { name: 'E2E Doctor' })).toBeVisible()
    await fits(page, 'doctors')
    await page.getByRole('button', { name: 'See free times of E2E Doctor' }).click()
    await page.getByRole('button', { name: 'Later' }).click()
    await page.getByRole('button', { name: '3:30 pm' }).click()

    const number = `9${String(Date.now()).slice(-9)}`
    await page.getByLabel('Mobile number').fill(number)
    await page.getByRole('button', { name: 'Send me a code' }).click()
    await page.getByLabel('Code from the SMS').fill('000')
    await fits(page, 'sign in')
    await page.getByLabel('Code from the SMS').fill(helper('booking_code', number))
    await page.getByRole('button', { name: 'Continue' }).click()

    await page.getByLabel('First name').fill('Webtest')
    await page.getByLabel('Gender').selectOption('female')
    await page.getByLabel('Age in years').fill('41')
    await fits(page, 'new patient')
    await page.getByRole('button', { name: 'Continue' }).click()
    await expect(page.getByText(/kept for you for/i)).toBeVisible()
    await fits(page, 'confirm')
    await page.getByRole('button', { name: 'Book this appointment' }).click()
    await expect(page.getByText('Your appointment is booked.', { exact: false })).toBeVisible()
    const mine = page.getByRole('article', { name: /3:30 pm/ })
    await expect(mine).toContainText('Booked')
    await fits(page, 'my appointments')

    const booked = (await list(day)).find(a => a.patient_name.startsWith('Webtest') && a.status === 'scheduled')!
    expect(booked.channel).toBe('web')

    // The link in a message needs no sign-in.
    const other = await browser.newContext({ viewport: { width: 390, height: 844 } })
    const linked = await other.newPage()
    await linked.goto(`${address}/appointment/${helper('booking_link', booked.id)}`)
    await linked.getByRole('button', { name: 'Choose another time' }).click()
    await linked.getByRole('button', { name: 'Later' }).click()
    await fits(linked, 'linked appointment')
    await linked.getByRole('button', { name: '4:30 pm' }).click()
    await expect(linked.getByText('Moved. This is your new time.')).toBeVisible()
    await expect(linked.getByRole('article', { name: /4:30 pm/ })).toBeVisible()
    await linked.goto(`${address}/appointment/wrong`)
    await expect(linked.getByRole('alert')).toContainText('not valid')
    await other.close()

    // A reload keeps the sign-in of this tab; the moved time shows, and is cancelled.
    await page.reload()
    await page.getByRole('button', { name: 'My appointments' }).click()
    await page.getByRole('article', { name: /4:30 pm/ }).getByRole('button', { name: 'Cancel appointment' }).click()
    await page.getByRole('alertdialog').or(page.getByRole('dialog')).getByRole('button', { name: 'Cancel appointment' }).click()
    await expect(page.getByText('You have no appointment to come.')).toBeVisible()
    expect((await list(day)).find(a => a.id === booked.id)!.status).toBe('cancelled')

    // Turned off: says so instead of showing doctors.
    await card.getByLabel(/patients may book/i).uncheck()
    await card.getByRole('button', { name: 'Save' }).click()
    await expect(card.getByText('Saved')).toBeVisible()
    await page.reload()
    await expect(page.getByText(/online booking is not open/i)).toBeVisible()
  } finally {
    await phone.close()
    await admin.request.put('/api/v1/settings/online-booking', { headers, data: { enabled: false } })
    await admin.request.delete(`/api/v1/doctor-schedules/${(await schedule.json()).id}`, { headers })
  }
})
