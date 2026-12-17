import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import PrescriptionLanguageCard from './PrescriptionLanguageCard'
import { RegisterPatientModal } from '@/components/shared/RegisterPatientModal'
import { translationService } from '@/services/translationService'
import { patientService } from '@/services/patientService'
import { consentService } from '@/services/consentService'

vi.mock('@/services/translationService', () => ({
  translationService: { settings: vi.fn(), setSecondLanguage: vi.fn(), catalogue: vi.fn(), upsert: vi.fn(), remove: vi.fn() },
}))
vi.mock('@/services/patientService', () => ({ patientService: { create: vi.fn() } }))
vi.mock('@/services/consentService', () => ({ consentService: { currentNotice: vi.fn() } }))

const service = vi.mocked(translationService)
const kannada = { code: 'kn', name: 'Kannada', native_name: 'ಕನ್ನಡ' }

function wrap(ui: React.ReactElement) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(consentService.currentNotice).mockResolvedValue(null as never)
})
afterEach(cleanup)

describe('A-51 prescription language (admin)', () => {
  it('chooses the second language', async () => {
    service.settings.mockResolvedValue({ second_language: null, supported: [kannada] })
    service.setSecondLanguage.mockResolvedValue({ second_language: 'kn', supported: [kannada] })
    wrap(<PrescriptionLanguageCard />)
    const select = await screen.findByLabelText('Second language')
    await screen.findByRole('option', { name: 'Kannada — ಕನ್ನಡ' })
    fireEvent.change(select, { target: { value: 'kn' } })
    await waitFor(() => expect(service.setSecondLanguage).toHaveBeenCalledWith('kn'))
    expect(service.catalogue).not.toHaveBeenCalled()
  })

  it('shows what is missing and saves the hospital wording', async () => {
    service.settings.mockResolvedValue({ second_language: 'kn', supported: [kannada] })
    service.catalogue.mockResolvedValue({
      language: 'kn',
      standard_keys: [{ kind: 'timing', source_key: 'after food', description: 'After food' },
                      { kind: 'timing', source_key: 'before food', description: 'Before food' }],
      translations: [{ id: 't1', language: 'kn', kind: 'timing', source_key: 'after food', text: 'ಊಟದ ನಂತರ' }],
      missing: { timing: ['before food'] },
    })
    service.upsert.mockResolvedValue({ id: 't2', language: 'kn', kind: 'timing', source_key: 'before food', text: 'ಊಟದ ಮೊದಲು' })
    wrap(<PrescriptionLanguageCard />)
    expect(await screen.findByDisplayValue('ಊಟದ ನಂತರ')).toBeInTheDocument()
    expect(screen.getByText('1 not translated')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Translation for Before food'), { target: { value: 'ಊಟದ ಮೊದಲು' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(service.upsert).toHaveBeenCalledWith(
      { language: 'kn', kind: 'timing', source_key: 'before food', text: 'ಊಟದ ಮೊದಲು' }))
  })
})

describe('A-51 patient language at registration', () => {
  async function fill() {
    fireEvent.change(screen.getByPlaceholderText(/first name/i), { target: { value: 'Asha' } })
    fireEvent.change(screen.getByPlaceholderText(/last name/i), { target: { value: 'Rao' } })
    fireEvent.change(screen.getByDisplayValue('Select gender'), { target: { value: 'female' } })
  }

  it('offers the hospital language and sends it with the patient', async () => {
    service.settings.mockResolvedValue({ second_language: 'kn', supported: [kannada] })
    vi.mocked(patientService.create).mockResolvedValue({ id: 'p1' } as never)
    wrap(<RegisterPatientModal onClose={vi.fn()} onSuccess={vi.fn()} prefillPhone="9876543210" />)
    const select = await screen.findByLabelText('Prescription language')
    await fill()
    fireEvent.change(select, { target: { value: 'kn' } })
    fireEvent.click(screen.getByRole('button', { name: /register patient/i }))
    await waitFor(() => expect(patientService.create).toHaveBeenCalled())
    expect(vi.mocked(patientService.create).mock.calls[0][0].preferred_language).toBe('kn')
  })

  it('has no language choice when the hospital prints English only', async () => {
    service.settings.mockResolvedValue({ second_language: null, supported: [kannada] })
    vi.mocked(patientService.create).mockResolvedValue({ id: 'p1' } as never)
    wrap(<RegisterPatientModal onClose={vi.fn()} onSuccess={vi.fn()} prefillPhone="9876543210" />)
    await fill()
    await waitFor(() => expect(service.settings).toHaveBeenCalled())
    expect(screen.queryByLabelText('Prescription language')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /register patient/i }))
    await waitFor(() => expect(patientService.create).toHaveBeenCalled())
    expect(vi.mocked(patientService.create).mock.calls[0][0].preferred_language).toBeUndefined()
  })
})
