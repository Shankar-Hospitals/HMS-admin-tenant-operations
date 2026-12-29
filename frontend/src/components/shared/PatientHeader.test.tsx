import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PatientHeader, { PatientIdentityLine } from './PatientHeader'

const { banner, status, role } = vi.hoisted(() => ({ banner: vi.fn(), status: vi.fn(), role: { value: 'doctor' } }))
vi.mock('@/services/patientClinicalService', () => ({ patientClinicalService: { banner, addAllergy: vi.fn() } }))
vi.mock('@/services/consentService', () => ({ consentService: { status } }))
vi.mock('@/features/auth/authStore', () => ({ useAuthStore: (pick: (s: unknown) => unknown) => pick({ user: { role: role.value } }) }))

const anu = { patient_id: 'p1', patient_name: 'Anu Testname', uhid: 'T-1', patient_age: '30 y', patient_gender: 'female', token_no: 7, priority: 'urgent' }
const show = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)

beforeEach(() => {
  role.value = 'doctor'
  banner.mockReset().mockResolvedValue({ allergies: [], alerts: [], known_no_allergies: null })
  status.mockReset().mockResolvedValue({ needs_consent: false, purposes: { treatment: { active: true } } })
})
afterEach(cleanup)

describe('PatientHeader (HMS-R034)', () => {
  it('shows name, UHID, age, sex, token, priority, allergies and consent', async () => {
    banner.mockResolvedValue({ allergies: [{ id: 'a', allergen: 'Penicillin', severity: 'severe' }], alerts: [] })
    show(<PatientHeader patient={anu} title="Consultation" />)
    expect(screen.getByRole('heading', { name: 'Consultation — Anu Testname' })).toBeInTheDocument()
    expect(screen.getByText('T-1 · 30 y · Female')).toBeInTheDocument()
    expect(screen.getByText('#7')).toBeInTheDocument()
    expect(screen.getByText('Urgent')).toBeInTheDocument()
    expect(await screen.findByText('Penicillin')).toBeInTheDocument()
    expect(await screen.findByText('Consent given')).toBeInTheDocument()
  })

  it('tells two patients with the same name apart on their cards', () => {
    show(<><PatientIdentityLine patient={anu} /><PatientIdentityLine patient={{ ...anu, uhid: 'T-2', patient_age: '61 y', patient_gender: 'male' }} /></>)
    expect(screen.getByText('T-1 · 30 y · Female')).toBeInTheDocument()
    expect(screen.getByText('T-2 · 61 y · Male')).toBeInTheDocument()
  })

  it('says when allergies could not be loaded, and when none are recorded', async () => {
    const { unmount } = show(<PatientHeader patient={anu} />)
    expect(await screen.findByText('No allergies recorded')).toBeInTheDocument()
    unmount()
    banner.mockRejectedValue(new Error('down'))
    show(<PatientHeader patient={anu} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Allergies could not be loaded')
  })

  it.each([
    [{ needs_consent: true, purposes: { treatment: null } }, 'Consent not recorded'],
    [{ needs_consent: true, purposes: { treatment: { active: true } } }, 'Privacy notice changed: ask consent again'],
    [{ needs_consent: false, purposes: { treatment: { active: false, withdrawn_at: '2026-01-01' } } }, 'Consent to treatment withdrawn'],
    [{ needs_consent: false, purposes: { treatment: { active: false } } }, 'Consent to treatment declined'],
  ])('shows the state of consent', async (answer, text) => {
    status.mockResolvedValue(answer)
    show(<PatientHeader patient={anu} />)
    expect(await screen.findByText(text)).toBeInTheDocument()
  })

  it('never says consent was given when nobody asked', async () => {
    status.mockResolvedValue({ needs_consent: false, purposes: { treatment: null } })
    show(<PatientHeader patient={anu} />)
    expect(await screen.findByText('No allergies recorded')).toBeInTheDocument()
    expect(screen.queryByText(/consent/i)).toBeNull()
  })

  it('asks for nothing the role may not see', () => {
    role.value = 'billing_officer'
    show(<PatientHeader patient={anu} />)
    expect(screen.getByText('T-1 · 30 y · Female')).toBeInTheDocument()
    expect(banner).not.toHaveBeenCalled()
    expect(status).not.toHaveBeenCalled()
  })
})
