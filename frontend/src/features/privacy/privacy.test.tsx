import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { RegisterPatientModal } from '@/components/shared/RegisterPatientModal'
import PatientConsentPanel from './PatientConsentPanel'
import { consentService, type ConsentStatus } from '@/services/consentService'
import { patientService } from '@/services/patientService'

vi.mock('@/services/consentService', async () => {
  const actual = await vi.importActual<typeof import('@/services/consentService')>('@/services/consentService')
  return {
    ...actual,
    consentService: { currentNotice: vi.fn(), status: vi.fn(), capture: vi.fn(), withdraw: vi.fn(), listNotices: vi.fn(), publish: vi.fn() },
  }
})
vi.mock('@/services/patientService', () => ({ patientService: { create: vi.fn() } }))

const notice = { id: 'n2', version: 2, text_en: 'We use your information to treat you.', local_language: 'kn',
  text_local: 'ಚಿಕಿತ್ಸೆಗಾಗಿ', published_at: '2026-12-14T08:00:00Z' }

function wrap(ui: React.ReactElement) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(consentService.currentNotice).mockResolvedValue(notice)
})
afterEach(cleanup)

describe('A-48 registration consent', () => {
  async function fillPatient() {
    wrap(<RegisterPatientModal onClose={vi.fn()} onSuccess={vi.fn()} prefillPhone="9876543210" />)
    await screen.findByRole('region', { name: /privacy notice and consent/i })
    fireEvent.change(screen.getByPlaceholderText(/first name/i), { target: { value: 'Asha' } })
    fireEvent.change(screen.getByPlaceholderText(/last name/i), { target: { value: 'Rao' } })
    fireEvent.change(screen.getByDisplayValue('Select gender'), { target: { value: 'female' } })
  }

  it('needs the notice to be shown, then sends the answers with the current version', async () => {
    vi.mocked(patientService.create).mockResolvedValue({ id: 'p1' } as never)
    await fillPatient()
    expect(screen.getByText('ಚಿಕಿತ್ಸೆಗಾಗಿ')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /register patient/i }))
    expect(await screen.findByText(/show the privacy notice to the patient/i)).toBeInTheDocument()
    expect(patientService.create).not.toHaveBeenCalled()

    fireEvent.click(screen.getByLabelText(/notice was shown or read out/i))
    fireEvent.click(screen.getByLabelText(/for my treatment/i))
    fireEvent.click(screen.getByLabelText(/reminders and other non-essential messages/i))
    fireEvent.click(screen.getByRole('button', { name: /register patient/i }))
    await waitFor(() => expect(patientService.create).toHaveBeenCalled())
    expect(vi.mocked(patientService.create).mock.calls[0][0].consent).toEqual({
      notice_version: 2, purposes: { treatment: true, messaging: true, research: false },
    })
  })
})

describe('A-48 patient consent panel', () => {
  const given: ConsentStatus = {
    current_notice_version: 2, needs_consent: false,
    purposes: {
      treatment: { granted: true, active: true, notice_version: 2, channel: 'reception', given_at: '2026-12-14T08:00:00Z' },
      messaging: { granted: true, active: true, notice_version: 2, channel: 'reception', given_at: '2026-12-14T08:00:00Z' },
      research: { granted: false, active: false, notice_version: 2, channel: 'reception', given_at: '2026-12-14T08:00:00Z' },
    },
  }

  it('asks again when the notice changed', async () => {
    vi.mocked(consentService.status).mockResolvedValue({ ...given, current_notice_version: 3, needs_consent: true })
    vi.mocked(consentService.currentNotice).mockResolvedValue({ ...notice, version: 3 })
    vi.mocked(consentService.capture).mockResolvedValue(given)
    wrap(<PatientConsentPanel patientId="p1" />)
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/privacy notice has changed/i)
    const save = within(alert).getByRole('button', { name: /save consent/i })
    expect(save).toBeDisabled()
    fireEvent.click(within(alert).getByLabelText(/notice was shown or read out/i))
    fireEvent.click(within(alert).getByLabelText(/for my treatment/i))
    fireEvent.click(save)
    await waitFor(() => expect(consentService.capture).toHaveBeenCalledWith('p1', {
      notice_version: 3, purposes: { treatment: true, messaging: false, research: false },
    }))
  })

  it('withdraws messaging consent with a reason', async () => {
    vi.mocked(consentService.status).mockResolvedValue(given)
    vi.mocked(consentService.withdraw).mockResolvedValue(given)
    wrap(<PatientConsentPanel patientId="p1" />)
    const list = await screen.findByRole('list', { name: 'Consent' })
    expect(within(list).getAllByText('Given')).toHaveLength(2)
    expect(within(list).getByText('Declined')).toBeInTheDocument()
    const messaging = within(list).getByText(/reminders/i).closest('li')!
    fireEvent.click(within(messaging).getByRole('button', { name: 'Withdraw' }))
    fireEvent.change(screen.getByLabelText(/reason/i), { target: { value: 'No more reminders' } })
    fireEvent.click(screen.getByRole('button', { name: /confirm withdrawal/i }))
    await waitFor(() => expect(consentService.withdraw).toHaveBeenCalledWith('p1', 'messaging', 'No more reminders'))
  })
})
