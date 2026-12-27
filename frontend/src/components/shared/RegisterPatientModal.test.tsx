import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { patientService } from '@/services/patientService'
import { RegisterPatientModal } from './RegisterPatientModal'

vi.mock('@/services/patientService', () => ({ patientService: { create: vi.fn() } }))
vi.mock('@/services/consentService', () => ({ consentService: { currentNotice: vi.fn().mockResolvedValue(null) } }))
vi.mock('@/services/translationService', () => ({
  translationService: { settings: vi.fn().mockResolvedValue({ supported: [], second_language: null }) },
}))

const fill = (name: string, value: string) =>
  fireEvent.change(document.querySelector(`[name="${name}"]`)!, { target: { value } })

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(patientService.create).mockResolvedValue({ id: 'patient-1' } as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RegisterPatientModal onClose={vi.fn()} onSuccess={vi.fn()} />
    </QueryClientProvider>,
  )
})
afterEach(cleanup)

describe('RegisterPatientModal', () => {
  it('names each field that stops the patient being registered', async () => {
    fill('phone', '123')
    fill('aadhar_number', '1234')
    fireEvent.click(screen.getByRole('button', { name: 'Register Patient' }))

    expect(await screen.findAllByText('Required')).toHaveLength(2)
    expect(screen.getByText('Enter valid phone')).toBeInTheDocument()
    expect(screen.getByText('Select gender', { selector: 'p' })).toBeInTheDocument()
    expect(screen.getByText('Aadhaar must be exactly 12 digits')).toBeInTheDocument()
    expect(patientService.create).not.toHaveBeenCalled()
  })

  it('registers once the fields are corrected', async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Register Patient' }))
    fill('first_name', 'Test')
    fill('last_name', 'Patient')
    fill('phone', '9000000000')
    fill('gender', 'female')
    fireEvent.click(screen.getByRole('button', { name: 'Register Patient' }))
    await waitFor(() => expect(patientService.create).toHaveBeenCalledTimes(1))
  })
})
