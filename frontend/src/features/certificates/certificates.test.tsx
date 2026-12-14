import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import CertificatesPanel from './CertificatesPanel'
import { certificateService, type CertificateList } from '@/services/certificateService'

vi.mock('@/services/certificateService', async () => {
  const actual = await vi.importActual<typeof import('@/services/certificateService')>('@/services/certificateService')
  return {
    ...actual,
    download: vi.fn(),
    certificateService: {
      templates: vi.fn(), forVisit: vi.fn(), forPatient: vi.fn(), issue: vi.fn(), cancel: vi.fn(), pdf: vi.fn(),
      createConsent: vi.fn(), sign: vi.fn(), uploadScan: vi.fn(), cancelConsent: vi.fn(), consentPdf: vi.fn(),
      signedFile: vi.fn(),
    },
  }
})

const svc = vi.mocked(certificateService)

const list: CertificateList = {
  certificates: [
    { id: 'c1', certificate_number: 'MC-000002', visit_id: 'v1', patient_id: 'p1', kind: 'sick_leave', from_date: '2026-12-14',
      to_date: '2026-12-16', days: 3, body: 'Rest advised', status: 'ISSUED', issued_on: '2026-12-14', created_at: '2026-12-14T08:00:00Z' },
    { id: 'c0', certificate_number: 'MC-000001', visit_id: 'v1', patient_id: 'p1', kind: 'fitness', from_date: '2026-12-15',
      body: 'Fit', status: 'CANCELLED', cancel_reason: 'Wrong date', issued_on: '2026-12-14', created_at: '2026-12-14T07:00:00Z' },
  ],
  consent_forms: [
    { id: 'f1', consent_number: 'CF-000001', visit_id: 'v1', patient_id: 'p1', procedure_name: 'Incision and drainage',
      body: 'I consent', status: 'PENDING_SIGNATURE', created_at: '2026-12-14T08:00:00Z' },
  ],
}

function wrap(ui: React.ReactElement) {
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  svc.forVisit.mockResolvedValue(list)
  svc.forPatient.mockResolvedValue(list)
  svc.templates.mockResolvedValue([])
})
afterEach(cleanup)

describe('A-27 certificates and consent forms', () => {
  it('lists certificates with cancelled ones kept and marked', async () => {
    wrap(<CertificatesPanel patientId="p1" />)
    const cancelled = (await screen.findByText('MC-000001')).closest('li')!
    expect(within(cancelled).getByText('Cancelled')).toBeInTheDocument()
    expect(within(cancelled).getByText('(Wrong date)')).toBeInTheDocument()
    expect(within(screen.getByText('MC-000002').closest('li')!).getByText('Issued')).toBeInTheDocument()
    expect(screen.getByText('Awaiting signature')).toBeInTheDocument()
    // the patient record has no issue buttons, and nothing to sign or cancel without those rights
    expect(screen.queryByRole('button', { name: 'Medical certificate' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Record signature' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Cancel' })).toBeNull()
  })

  it('issues a sick leave certificate only once both dates are given', async () => {
    svc.issue.mockResolvedValue(list.certificates[0])
    wrap(<CertificatesPanel visitId="v1" patientId="p1" canIssue />)
    fireEvent.click(await screen.findByRole('button', { name: 'Medical certificate' }))
    const issue = screen.getByRole('button', { name: 'Issue certificate' })
    fireEvent.change(screen.getByLabelText('Rest from'), { target: { value: '2026-12-14' } })
    expect(issue).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Rest to'), { target: { value: '2026-12-16' } })
    fireEvent.change(screen.getByLabelText('Diagnosis on certificate'), { target: { value: 'Viral fever' } })
    fireEvent.click(issue)
    await waitFor(() => expect(svc.issue).toHaveBeenCalledWith({
      visit_id: 'v1', kind: 'sick_leave', template_id: undefined, from_date: '2026-12-14', to_date: '2026-12-16',
      diagnosis: 'Viral fever', addressed_to: undefined, remarks: undefined,
    }))
  })

  it('cancels only with a reason', async () => {
    svc.cancel.mockResolvedValue({ ...list.certificates[0], status: 'CANCELLED' })
    wrap(<CertificatesPanel patientId="p1" canCancel />)
    const row = (await screen.findByText('MC-000002')).closest('li')!
    fireEvent.click(within(row).getByRole('button', { name: 'Cancel' }))
    const confirm = within(row).getByRole('button', { name: 'Confirm cancel' })
    expect(confirm).toBeDisabled()
    fireEvent.change(within(row).getByLabelText('Reason for cancelling'), { target: { value: 'Issued in error' } })
    fireEvent.click(confirm)
    await waitFor(() => expect(svc.cancel).toHaveBeenCalledWith('c1', 'Issued in error'))
  })

  it('records a guardian signing on a scanned paper form', async () => {
    svc.uploadScan.mockResolvedValue({ ...list.consent_forms[0], status: 'SIGNED' })
    wrap(<CertificatesPanel patientId="p1" canSign />)
    fireEvent.click(await screen.findByRole('button', { name: 'Record signature' }))
    fireEvent.click(screen.getByLabelText(/upload signed paper form/i))
    fireEvent.change(screen.getByLabelText('Signer name'), { target: { value: 'Lakshmi' } })
    fireEvent.click(screen.getByLabelText(/guardian signs/i))
    const save = screen.getByRole('button', { name: 'Save signature' })
    const scan = new File(['%PDF-1.4'], 'consent.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText('Signed form file'), { target: { files: [scan] } })
    expect(save).toBeDisabled()                                   // a guardian must give their relation
    fireEvent.change(screen.getByLabelText('Relation to patient'), { target: { value: 'mother' } })
    fireEvent.click(save)
    await waitFor(() => expect(svc.uploadScan).toHaveBeenCalledWith('f1', scan,
      { signer_name: 'Lakshmi', signer_relation: 'mother', witness_name: undefined }))
  })
})
