/** HMS-R035: the notes-first consultation screen on an ordinary clinic monitor. */
import { execFileSync } from 'node:child_process'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { expect, test, type Locator, type Page } from '@playwright/test'

const doctor = { username: 'e2e_doctor_task7', password: 'E2eDoctor@123' }
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..')

function resetVisit() {
  execFileSync(process.env.E2E_PYTHON ?? process.env.PYTHON ?? 'python', [
    path.join(repoRoot, 'backend', 'tests', 'e2e_seed_task7.py'), 'reset_task7_scenario',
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

async function login(page: Page) {
  await page.goto('/login')
  await page.getByPlaceholder(/you@hospital\.in or your username/i).fill(doctor.username)
  await page.locator('input[type="password"]').fill(doctor.password)
  await page.getByRole('button', { name: /sign in/i }).click()
  await expect(page).toHaveURL(/doctor/)
}

/** Really on the screen: inside the window and not covered by something else. */
async function expectInView(target: Locator) {
  await expect(target).toBeVisible()
  await expect.poll(() => target.evaluate(el => {
    const r = el.getBoundingClientRect()
    return [r.top + 2, r.bottom - 2].every(y => el.contains(document.elementFromPoint(r.left + r.width / 2, y)))
  })).toBe(true)
}

test.use({ viewport: { width: 1366, height: 768 } })
test.setTimeout(90_000)

test.describe.serial('Notes-first consultation layout', () => {
  test.beforeEach(() => resetVisit())
  test.afterAll(() => resetVisit())

  test('a doctor turns it on, sees the notes without scrolling and prescribes one medicine in 7 clicks or fewer', async ({ page }) => {
    await login(page)
    await page.goto('/doctor/consultation')
    await page.getByRole('button', { name: 'Try the new layout' }).click()
    await expect(page.getByRole('button', { name: 'Go back to the earlier layout' })).toBeVisible()

    let clicks = 0
    const click = async (target: Locator) => { clicks += 1; await target.click() }

    await click(page.getByRole('button', { name: /E2E Patient.*click to continue/ }))
    const complaint = page.getByPlaceholder(/what brings the patient in today/i)
    await expect(complaint).toHaveValue('E2E cough')      // the nurse's words, ready to change
    await expectInView(complaint)
    await expectInView(page.getByRole('button', { name: 'Complete Consultation' }))
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeVisible()
    await complaint.fill('E2E cough for three days')

    await click(page.getByRole('button', { name: /save & write prescription/i }))
    await expect(page).toHaveURL(/doctor\/prescription/)
    await expect(page.getByRole('heading', { name: 'Vitals' })).toBeVisible()
    await click(page.getByRole('button', { name: /add medicine/i }))
    await expect(page.getByLabel('Drug name, medicine 1')).toBeFocused()
    await page.keyboard.type('E2E Dolo')
    await click(page.getByRole('button', { name: /E2E Paracetamol.*500.*Tablet/i }))
    await expect(page.getByLabel('Dose *')).toBeFocused()
    await page.keyboard.type('1')
    const finish = page.getByRole('button', { name: 'Complete Consultation' })
    await expectInView(finish)
    await click(finish)
    await click(page.getByRole('button', { name: /yes, complete consultation/i }))
    await expect(page.getByRole('heading', { name: 'Consultation completed' })).toBeVisible()
    expect(clicks).toBeLessThanOrEqual(7)
  })

  test('the choice is kept on another computer, and the less used panels stay one click away', async ({ page }) => {
    await login(page)
    await page.goto('/doctor/consultation')
    await expect(page.getByRole('button', { name: 'Go back to the earlier layout' })).toBeVisible()
    await page.getByRole('button', { name: /E2E Patient.*click to continue/ }).click()
    const certificates = page.getByRole('heading', { name: /certificates/i })
    await expect(certificates).toBeHidden()
    await page.getByRole('button', { name: /^More: opinion/ }).click()
    await expect(certificates).toBeVisible()
    await page.getByRole('button', { name: /^Patient lists/ }).click()
    await expect(page.getByRole('heading', { name: 'Patients for Consultation' })).toBeVisible()

    await page.goto('/doctor/consultation')
    await page.getByRole('button', { name: 'Go back to the earlier layout' }).click()
    await expect(page.getByRole('button', { name: 'Try the new layout' })).toBeVisible()
  })
})
