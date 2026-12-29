// @vitest-environment node
import { expect, it } from 'vitest'
import { statusText } from './lib/statuses'

/** HMS-R039: pages are built from the shared parts, so that a window, a title or a status looks and reads the same everywhere. */
const files = Object.entries(import.meta.glob('./**/*.tsx', { query: '?raw', import: 'default', eager: true }) as Record<string, string>)
  .filter(([file]) => !file.includes('.test.'))
const using = (pattern: RegExp, except: string[] = []) =>
  files.filter(([file, code]) => pattern.test(code) && !except.some(name => file.endsWith(`/${name}.tsx`))).map(([file]) => file)

it('opens windows with Dialog or ConfirmDialog', () => {
  expect(using(/role="(alert)?dialog"/, ['RegisterPatientModal'])).toEqual([])   // its question inside the window
  expect(using(/fixed inset-0/, ['Dialog', 'Sidebar'])).toEqual([])
  expect(using(/window\.(confirm|prompt|alert)\(|(?<![\w.])(confirm|prompt|alert)\(/)).toEqual([])
})

it('titles pages with PageHeader', () => {
  // Public and patient-facing screens have their own look; the last three carry an icon or a line above the title.
  expect(using(/<h1/, ['PageHeader', 'NotFoundPage', 'PageLoading', 'PatientHeader', 'LoginPage', 'ChangePasswordPage', 'PosScreen', 'TokenDisplayPage', 'PatientScreenPage',
    'InventoryCountPage', 'RetailSalePage', 'PharmacyDashboardPage'])).toEqual([])
})

it('never shows a status code', () => {
  expect(using(/\{[\w.!?]*(\.|_)status\}\s*</)).toEqual([])
  expect(using(/status\.(replace|replaceAll|toLowerCase|toUpperCase)\(/)).toEqual([])
})

it('names a status in words, by the kind of record', () => {
  expect(statusText('appointment', 'checked_in')).toBe('Arrived')
  expect(statusText('token', 'checked_in')).toBe('In queue')
  expect(statusText('bill', 'draft')).toBe('Unpaid')
  expect(statusText('purchase', 'DRAFT')).toBe('Draft')
  expect(statusText('stock', 'some_new_code')).toBe('Some new code')
})
