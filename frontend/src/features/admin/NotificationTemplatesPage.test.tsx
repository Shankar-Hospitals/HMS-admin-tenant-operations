import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import NotificationTemplatesPage from './NotificationTemplatesPage'
import { missingVariables, notificationTemplateService, refLabel, templateRefError } from '@/services/notificationTemplateService'

vi.mock('@/services/patientMessageService', () => ({ patientMessageService: {
  summary: () => Promise.resolve({ days: [], stuck: 0 }), failed: () => Promise.resolve([]) } }))
vi.mock('@/services/notificationTemplateService', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/services/notificationTemplateService')>()
  return { ...actual, notificationTemplateService: { list: vi.fn(), keys: vi.fn(), create: vi.fn(), update: vi.fn() } }
})

const service = vi.mocked(notificationTemplateService)
const SID = 'HX' + 'a'.repeat(32)
const APPT = ['patient_name', 'hospital_name', 'appointment_date', 'appointment_time', 'doctor_name']
const existing = {
  id: 't1', template_key: 'appt_confirmed', channel: 'sms' as const, language: 'en', provider: 'msg91' as const,
  provider_template_ref: 'flow-1', dlt_template_id: null, variables: APPT, buttons: [], has_document: false,
  is_active: true, created_at: '2026-12-01T00:00:00Z', updated_at: '2026-12-01T00:00:00Z',
}
const renderPage = () => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><NotificationTemplatesPage /></QueryClientProvider>,
)

beforeEach(() => {
  vi.clearAllMocks()
  service.list.mockResolvedValue([existing])
  service.keys.mockResolvedValue([
    { template_key: 'appt_reminder', description: 'Reminder', variables: APPT, channels: ['whatsapp', 'sms'] },
    { template_key: 'otp', description: 'Sign-in code', variables: ['otp', 'expiry_minutes'], channels: ['sms'] },
  ])
  service.create.mockResolvedValue({ ...existing, id: 't2' })
  service.update.mockResolvedValue({ ...existing, is_active: false })
})
afterEach(cleanup)

describe('NotificationTemplatesPage (A-05b)', () => {
  it('lists templates with their vendor', async () => {
    renderPage()
    expect(await screen.findByText('flow-1')).toBeInTheDocument()
    expect(screen.getByText('MSG91')).toBeInTheDocument()
  })

  it('creates a Twilio template with the variables of the chosen message', async () => {
    renderPage()
    await screen.findByText('flow-1')
    fireEvent.click(screen.getByRole('button', { name: 'Add template' }))
    await waitFor(() => expect(screen.getByRole('option', { name: /otp — Sign-in code/ })).toBeInTheDocument())
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'otp' } })
    expect(screen.getByLabelText('Variables')).toHaveValue('otp, expiry_minutes')
    expect(screen.getByLabelText('Channel')).toHaveValue('sms')                 // OTP is SMS only
    fireEvent.change(screen.getByLabelText('Vendor'), { target: { value: 'twilio' } })
    const save = screen.getByRole('button', { name: 'Save template' })
    fireEvent.change(screen.getByLabelText('Template reference'), { target: { value: 'nope' } })
    expect(save).toBeDisabled()
    expect(screen.getByText(/HX followed by 32 hex/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Template reference'), { target: { value: SID } })
    expect(save).toBeEnabled()
    fireEvent.click(save)
    await waitFor(() => expect(service.create).toHaveBeenCalledWith({
      template_key: 'otp', channel: 'sms', language: 'en', provider: 'twilio', provider_template_ref: SID,
      dlt_template_id: null, variables: ['otp', 'expiry_minutes'], buttons: [], has_document: false, is_active: true,
    }))
    expect(await screen.findByRole('status')).toHaveTextContent('Template saved')
  })

  it('deactivates a template', async () => {
    renderPage()
    await screen.findByText('flow-1')
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate' }))
    await waitFor(() => expect(service.update).toHaveBeenCalledWith('t1', { is_active: false }))
  })

  it('shows the API error when saving fails', async () => {
    service.create.mockRejectedValue({ response: { data: { detail: 'A template for this key, channel, language and vendor already exists' } } })
    renderPage()
    await screen.findByText('flow-1')
    fireEvent.click(screen.getByRole('button', { name: 'Add template' }))
    await waitFor(() => expect(screen.getByRole('option', { name: /appt_reminder/ })).toBeInTheDocument())
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'appt_reminder' } })
    fireEvent.change(screen.getByLabelText('Template reference'), { target: { value: 'appt_reminder_wa' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save template' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('already exists')
  })
})

describe('template helpers', () => {
  it('labels and checks the vendor reference', () => {
    expect(refLabel('msg91', 'sms')).toBe('MSG91 SMS flow ID')
    expect(refLabel('twilio', 'whatsapp')).toMatch(/Content SID/)
    expect(templateRefError('twilio', SID)).toBeNull()
    expect(templateRefError('twilio', 'HX12')).toMatch(/32 hex/)
    expect(templateRefError('msg91', ' ')).toMatch(/required/)
    expect(missingVariables({ template_key: 'otp', description: '', variables: ['otp', 'expiry_minutes'], channels: ['sms'] }, ['otp'])).toEqual(['expiry_minutes'])
  })
})
