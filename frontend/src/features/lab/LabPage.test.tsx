import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import LabPage from './LabPage'
import { labService } from '@/services/labService'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/labService', () => ({
  labService: {
    listOrders: vi.fn(), updateStatus: vi.fn(), rejectOrder: vi.fn(), enterResults: vi.fn(),
    verifyResults: vi.fn(), uploadReport: vi.fn(), openReport: vi.fn(),
  },
}))

const mockedLabService = vi.mocked(labService)
const processingOrder = {
  id: 'order-1', visit_id: 'visit-1', patient_name: 'Asha Patient', doctor_name: 'Doctor One',
  status: 'processing' as const, ordered_at: '2026-09-01T08:00:00Z',
  tests: [{ test_code: 'CBC', test_name: 'Complete Blood Count' }],
}

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}>
      <LabPage />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  mockedLabService.listOrders.mockResolvedValue([processingOrder])
  mockedLabService.updateStatus.mockResolvedValue(processingOrder)
  mockedLabService.enterResults.mockResolvedValue({
    id: 'result-1', lab_order_id: 'order-1', results: { CBC: 'normal' }, reported_at: '2026-09-01T09:00:00Z',
  })
  mockedLabService.verifyResults.mockResolvedValue({ ...processingOrder, status: 'verified' })
})
afterEach(cleanup)

describe('LabPage', () => {
  it('renders the empty worklist state', async () => {
    mockedLabService.listOrders.mockResolvedValue([])
    renderPage()
    expect(await screen.findByText('No pending lab orders')).toBeInTheDocument()
  })

  it('offers nothing for an order that is not paid yet, and lists it last', async () => {
    mockedLabService.listOrders.mockResolvedValue([
      { ...processingOrder, id: 'order-2', patient_name: 'Unpaid Patient', status: 'ordered', payment: 'waiting' },
      { ...processingOrder, status: 'sample_pending', payment: 'paid' },
    ])
    renderPage()
    expect(await screen.findByText('Waiting for payment at the billing desk')).toBeInTheDocument()
    expect(screen.getByText(/1 active · 1 waiting for payment/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Await Sample' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Collect Sample' })).toBeInTheDocument()
    expect(screen.getAllByText(/Patient$/).map(e => e.textContent)).toEqual(['Asha Patient', 'Unpaid Patient'])
  })

  it('opens result entry and submits values through the dedicated result endpoint', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Enter Results' }))
    expect(await screen.findByRole('heading', { name: /^Enter Lab Results/ })).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText('Enter value…'), { target: { value: '15.2' } })
    fireEvent.change(screen.getByPlaceholderText(/Observations/), { target: { value: 'Repeat confirmed' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Results' }))

    await waitFor(() => expect(mockedLabService.enterResults).toHaveBeenCalledWith('order-1', {
      results: { CBC: '15.2' }, notes: 'Repeat confirmed',
    }))
    expect(mockedLabService.updateStatus).not.toHaveBeenCalled()
  })

  it('uses lifecycle and verification endpoints for their respective states', async () => {
    mockedLabService.listOrders.mockResolvedValueOnce([
      { ...processingOrder, id: 'ordered-1', status: 'ordered' },
      { ...processingOrder, id: 'ready-1', status: 'result_ready' },
    ])
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Await Sample' }))
    fireEvent.click(screen.getByRole('button', { name: 'Verify Results' }))

    await waitFor(() => expect(mockedLabService.updateStatus).toHaveBeenCalledWith('ordered-1', 'sample_pending'))
    await waitFor(() => expect(mockedLabService.verifyResults).toHaveBeenCalledWith('ready-1', false))
  })

  it('asks the lab to confirm critical values before they are verified (HMS-R017)', async () => {
    mockedLabService.listOrders.mockResolvedValue([{ ...processingOrder, status: 'result_ready' }])
    mockedLabService.verifyResults.mockRejectedValueOnce({ response: { status: 409, data: { detail: {
      code: 'CRITICAL_CONFIRMATION_REQUIRED',
      critical: [{ key: 'HB', test_name: 'Haemoglobin', value: '3.1', unit: 'g/dL', direction: 'low', limit: 7 }],
    } } } })
    renderPage()
    fireEvent.click(await screen.findByText('1 resulted orders'))
    fireEvent.click(screen.getByRole('button', { name: 'Verify Results' }))
    expect(await screen.findByRole('alertdialog')).toHaveTextContent('Haemoglobin 3.1 g/dL, below 7')
    expect(mockedLabService.verifyResults).toHaveBeenCalledTimes(1)
    fireEvent.click(screen.getByRole('button', { name: 'Values are correct, verify' }))
    await waitFor(() => expect(mockedLabService.verifyResults).toHaveBeenLastCalledWith('order-1', true))
    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument())
  })

  it('sends a result the lab marks critical by hand', async () => {
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Enter Results' }))
    fireEvent.change(await screen.findByPlaceholderText('Enter value…'), { target: { value: 'Blast cells' } })
    fireEvent.click(screen.getByRole('checkbox', { name: 'Mark CBC critical' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save Results' }))
    await waitFor(() => expect(mockedLabService.enterResults).toHaveBeenCalledWith('order-1', expect.objectContaining({
      results: { CBC: 'Blast cells' }, critical_flags: { CBC: true },
    })))
  })

  it('shows whether a doctor has seen a critical result', async () => {
    mockedLabService.listOrders.mockResolvedValue([{
      ...processingOrder, status: 'verified',
      result: { id: 'r', lab_order_id: 'order-1', results: { CBC: '3.1' }, reported_at: '2026-09-01T09:00:00Z',
        flags: { CBC: { level: 'critical', direction: 'low', limit: 7, source: 'limits' } } },
      critical_alert: { created_at: '2026-09-01T09:00:00Z' },
    }])
    renderPage()
    expect(await screen.findByText('CBC 3.1: Critical low')).toBeInTheDocument()
    expect(screen.getByText('No doctor has acknowledged this yet')).toBeInTheDocument()
  })

  it('rejects a sample only with a reason, and shows why until a new one is taken (HMS-R018)', async () => {
    mockedLabService.rejectOrder.mockResolvedValue({ ...processingOrder, status: 'rejected' })
    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Reject Sample' }))
    const confirm = screen.getByRole('button', { name: 'Reject sample' })
    expect(confirm).toBeDisabled()
    fireEvent.click(screen.getByRole('radio', { name: 'Another reason' }))
    expect(confirm).toBeDisabled()
    fireEvent.click(screen.getByRole('radio', { name: 'Clotted' }))
    mockedLabService.listOrders.mockResolvedValue([{
      ...processingOrder, status: 'rejected', patient_arrival: { status: 'IN_SERVICE', presented_at: '2026-09-01T08:05:00Z' },
      samples: [{ id: 's1', label: 'S-000007', attempt: 1, rejected_at: '2026-09-01T09:00:00Z', rejection_reason: 'Clotted' }],
    }])
    fireEvent.click(confirm)
    await waitFor(() => expect(mockedLabService.rejectOrder).toHaveBeenCalledWith('order-1', 'Clotted'))
    expect(await screen.findByText('Sample S-000007 rejected: Clotted')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Take new sample' }))
    await waitFor(() => expect(mockedLabService.updateStatus).toHaveBeenCalledWith('order-1', 'sample_pending'))
  })

  it('shows whether the patient has come', async () => {
    mockedLabService.listOrders.mockResolvedValue([
      { ...processingOrder, id: 'a', status: 'ordered', patient_arrival: null },
      { ...processingOrder, id: 'b', status: 'ordered', patient_arrival: { status: 'AWAITING_PATIENT' } },
      { ...processingOrder, id: 'c', status: 'sample_pending', patient_arrival: { status: 'PRESENTED', presented_at: '2026-09-01T08:05:00Z' } },
    ])
    renderPage()
    expect(await screen.findByText('The patient has not been sent to the lab yet')).toBeInTheDocument()
    expect(screen.getByText('The patient has not come to the lab yet')).toBeInTheDocument()
    expect(screen.getByText(/The patient came at/)).toBeInTheDocument()
  })

  it('says so when the results are saved but the report file is refused (HMS-R016)', async () => {
    mockedLabService.uploadReport.mockRejectedValue({ response: { status: 413, data: { detail: 'The file is larger than 10 MB' } } })
    const { container } = renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Enter Results' }))
    fireEvent.change(await screen.findByPlaceholderText('Enter value…'), { target: { value: '15.2' } })
    fireEvent.change(container.querySelector('input[type=file]')!, { target: { files: [new File(['x'], 'big.pdf')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Save Results' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The results are saved, but the report file is not: The file is larger than 10 MB')
    expect(screen.queryByRole('heading', { name: 'Enter Lab Results' })).not.toBeInTheDocument()
  })

  it('opens the report, and replaces it only before verification', async () => {
    const result = { id: 'r', lab_order_id: 'order-1', results: {}, reported_at: '2026-09-01T09:00:00Z', report_url: '/api/v1/lab/order-1/results/report' }
    mockedLabService.listOrders.mockResolvedValue([
      { ...processingOrder, status: 'result_ready', result }, { ...processingOrder, id: 'order-2', status: 'verified', result },
    ])
    mockedLabService.openReport.mockRejectedValue(new Error('blocked'))
    mockedLabService.uploadReport.mockResolvedValue(result)
    renderPage()
    const [view, second] = await screen.findAllByRole('button', { name: 'View Report', hidden: true })
    expect(second).toBeTruthy()
    fireEvent.click(view)
    expect(await screen.findByText('The report could not be opened. Try again.')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Replace report', hidden: true })).toHaveLength(1)
    const file = new File(['%PDF-'], 'new.pdf')
    fireEvent.change(screen.getByLabelText('Report file'), { target: { files: [file] } })
    await waitFor(() => expect(mockedLabService.uploadReport).toHaveBeenCalledWith('order-1', file))
  })
})
