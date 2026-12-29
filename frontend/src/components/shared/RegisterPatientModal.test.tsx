import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { patientService } from '@/services/patientService'
import { RegisterPatientModal } from './RegisterPatientModal'

vi.mock('@/services/patientService', () => ({ patientService: { create: vi.fn(), get: vi.fn() } }))
vi.mock('@/services/consentService', () => ({ consentService: { currentNotice: vi.fn().mockResolvedValue(null) } }))
vi.mock('@/services/translationService', () => ({
  translationService: { settings: vi.fn().mockResolvedValue({ supported: [], second_language: null }) },
}))

const fill = (name: string, value: string) =>
  fireEvent.change(document.querySelector(`[name="${name}"]`)!, { target: { value } })

const onClose = vi.fn()
const onSuccess = vi.fn()

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(patientService.create).mockResolvedValue({ id: 'patient-1' } as never)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <RegisterPatientModal onClose={onClose} onSuccess={onSuccess} />
    </QueryClientProvider>,
  )
})
afterEach(cleanup)

describe('RegisterPatientModal', () => {
  it('names each field that stops the patient being registered', async () => {
    fill('phone', '123')
    fill('aadhar_number', '1234')
    fireEvent.click(screen.getByRole('button', { name: 'Register Patient' }))

    expect(await screen.findAllByText('Required')).toHaveLength(1)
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

describe('RegisterPatientModal, faster and safer (HMS-R036)', () => {
  const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Register Patient' }))
  const required = () => { fill('first_name', 'Onename'); fill('phone', '9000000000'); fill('gender', 'male') }

  it('registers a patient with one name and an age instead of a birth date', async () => {
    required()
    fill('age', '34')
    submit()
    await waitFor(() => expect(patientService.create).toHaveBeenCalledWith(
      expect.objectContaining({ first_name: 'Onename', last_name: '', age: 34, dob: undefined, age_months: undefined })))
  })

  it('takes months for a baby, and refuses an age that is not a number', async () => {
    required()
    fill('age', '7m')
    submit()
    expect(await screen.findByText('Enter a whole number up to 130')).toBeInTheDocument()
    fill('age', '7')
    fireEvent.change(screen.getByLabelText('Age in'), { target: { value: 'months' } })
    submit()
    await waitFor(() => expect(patientService.create).toHaveBeenCalledWith(expect.objectContaining({ age: undefined, age_months: 7 })))
  })

  it('works out the age from a birth date, and sends no estimate', async () => {
    required()
    fill('age', '99')
    fill('dob', '2000-01-01')
    expect(screen.queryByLabelText('Age in')).not.toBeInTheDocument()
    submit()
    await waitFor(() => expect(patientService.create).toHaveBeenCalledWith(expect.objectContaining({ dob: '2000-01-01', age_months: undefined })))
    expect(vi.mocked(patientService.create).mock.calls[0][0].age).toBeGreaterThan(25)
    expect(vi.mocked(patientService.create).mock.calls[0][0].age).not.toBe(99)
  })

  it('closes at once when nothing was typed, and asks first when something was', () => {
    const outside = screen.getByRole('dialog').parentElement!
    fireEvent.click(outside)
    expect(onClose).toHaveBeenCalledTimes(1)

    fill('first_name', 'Half typed')
    for (const target of [outside, screen.getByRole('button', { name: 'Close' }), screen.getByRole('button', { name: 'Cancel' })]) {
      fireEvent.click(target)
      expect(screen.getByRole('alertdialog')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Keep typing' }))
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    }
    expect(onClose).toHaveBeenCalledTimes(1)
    expect(document.querySelector('[name="first_name"]')).toHaveValue('Half typed')
    fireEvent.click(outside)
    fireEvent.click(screen.getByRole('button', { name: 'Close and lose it' }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })

  it('goes on with the registered patient in one click', async () => {
    const found = { id: 'p-9', uhid: 'TEST-9', first_name: 'Onename', last_name: '', phone: '9000000000', patient_age: '34 y (est.)', patient_gender: 'male', matched_on: ['phone'] }
    vi.mocked(patientService.create).mockRejectedValue({ response: { status: 409, data: { detail: { duplicates: [found] } } } })
    vi.mocked(patientService.get).mockResolvedValue({ id: 'p-9', uhid: 'TEST-9' } as never)
    required()
    submit()
    fireEvent.click(await screen.findByRole('button', { name: 'Use this patient: Onename, TEST-9' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalled())
    expect(onSuccess.mock.calls[0][0]).toEqual({ id: 'p-9', uhid: 'TEST-9' })
    expect(screen.getByText('TEST-9 · 34 y (est.) · Male')).toBeInTheDocument()
    expect(patientService.create).toHaveBeenCalledTimes(1)
  })
})
