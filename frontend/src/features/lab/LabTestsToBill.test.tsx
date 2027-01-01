import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LabTestsToBill from './LabTestsToBill'
import { useAuthStore } from '@/features/auth/authStore'
import { labService, type LabOrderToBill } from '@/services/labService'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/labService', () => ({ labService: { toBill: vi.fn(), bill: vi.fn(), decline: vi.fn() } }))
const svc = vi.mocked(labService)

const order: LabOrderToBill = {
  id: 'o1', visit_id: 'v1', patient_name: 'Test Patient', uhid: 'UH-1', tests: ['CBC', 'TSH'], amount: '350.00',
  ordered_at: '2027-01-01T05:00:00Z', holds_lab: true, declined: false,
}
const Where = () => <p data-testid="at">{useLocation().search}</p>

function show(visitId?: string, hasLab = true) {
  useAuthStore.setState({ hasFeature: () => hasLab })
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={['/queue']}>
        <LabTestsToBill visitId={visitId} />
        <Routes><Route path="*" element={<Where />} /></Routes>
      </MemoryRouter>
    </QueryClientProvider>)
}

beforeEach(() => { vi.clearAllMocks(); svc.toBill.mockResolvedValue([order]) })
afterEach(cleanup)

it('puts the tests on the lab bill and opens it for payment', async () => {
  svc.bill.mockResolvedValue({ id: 'o1', visit_id: 'v1', invoice_id: 'i1' })
  show()
  expect(await screen.findByText(/CBC, TSH · ₹350.00/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Bill and take payment' }))
  await waitFor(() => expect(screen.getByTestId('at')).toHaveTextContent('?visitId=v1&invoiceId=i1'))
  expect(svc.bill).toHaveBeenCalledWith('o1')
})

it('records that the patient declines, with a reason', async () => {
  svc.decline.mockResolvedValue({ ...order, declined: true })
  show()
  fireEvent.click(await screen.findByRole('button', { name: 'Patient declines' }))
  fireEvent.change(screen.getByLabelText('Reason: Patient declines'), { target: { value: 'Too costly' } })
  fireEvent.click(screen.getByRole('button', { name: 'Confirm decline' }))
  await waitFor(() => expect(svc.decline).toHaveBeenCalledWith('o1', 'Too costly'))
})

it('shows what the patient declined today, what the lab does not wait for, and what has no price', async () => {
  svc.toBill.mockResolvedValue([
    { ...order, holds_lab: false, amount: null }, { ...order, id: 'o2', declined: true, holds_lab: false, decline_reason: 'Too costly' }])
  show()
  expect(await screen.findByText('Lab tests to bill (1)')).toBeInTheDocument()
  expect(screen.getByText('The lab is not waiting for this payment.')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Bill and take payment' })).toBeDisabled()
  expect(screen.getByText('Declined today: Too costly')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Bill after all' })).toBeEnabled()
})

it('is not there without a lab, or on a visit with nothing to bill', async () => {
  show(undefined, false)
  expect(svc.toBill).not.toHaveBeenCalled()
  cleanup()
  svc.toBill.mockResolvedValue([])
  show('v1')
  await waitFor(() => expect(svc.toBill).toHaveBeenCalledWith('v1'))
  expect(screen.queryByText(/Lab tests to bill/)).toBeNull()
})
