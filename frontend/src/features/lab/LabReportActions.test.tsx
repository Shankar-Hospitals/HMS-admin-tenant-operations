import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import LabPage from './LabPage'
import { labService } from '@/services/labService'
import type { LabOrder } from '@/types/common'

vi.mock('@/hooks/useWebSocket', () => ({ useWebSocket: vi.fn() }))
vi.mock('@/services/labService', () => ({
  labService: {
    listOrders: vi.fn(), openOwnReport: vi.fn(), openLabel: vi.fn(), sendReport: vi.fn(), correctResults: vi.fn(),
    verifyCorrection: vi.fn(), withdrawCorrection: vi.fn(), verifyResults: vi.fn(),
  },
}))
const service = vi.mocked(labService)

const verified: LabOrder = {
  id: 'order-1', visit_id: 'visit-1', patient_name: 'Test Patient', status: 'verified', ordered_at: '2026-09-01T08:00:00Z',
  tests: [{ test_code: 'HB', test_name: 'Haemoglobin' }, { test_code: 'K', test_name: 'Potassium' }],
  samples: [{ id: 's', label: 'S-000012', attempt: 1, collected_at: '2026-09-01T08:10:00Z' }] as LabOrder['samples'],
  result: { id: 'r', lab_order_id: 'order-1', results: { HB: '11' }, notes: 'Clear', reported_at: '2026-09-01T09:00:00Z' },
}
const waiting: LabOrder = { ...verified, corrections: [{ id: 'c', results: { HB: '14', K: '4' }, reason: 'Wrong tube', entered_at: '2026-09-01T10:00:00Z' }] }

const show = (...orders: LabOrder[]) => {
  service.listOrders.mockResolvedValue(orders)
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })}><LabPage /></QueryClientProvider>)
}
beforeEach(() => { vi.clearAllMocks() })
afterEach(cleanup)

it('prints the report and the label', async () => {
  service.openOwnReport.mockResolvedValue()
  service.openLabel.mockRejectedValue(new Error('x'))
  show(verified)
  fireEvent.click(await screen.findByRole('button', { name: 'Print report' }))
  await waitFor(() => expect(service.openOwnReport).toHaveBeenCalledWith('order-1'))
  fireEvent.click(screen.getByRole('button', { name: 'Print label' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The label could not be opened')
})

it('offers no report before the results are verified, and no label before a sample', async () => {
  show({ ...verified, status: 'result_ready', samples: [] })
  await screen.findByText('Test Patient')
  for (const name of ['Print report', 'Send to patient', 'Correct results', 'Print label']) expect(screen.queryByRole('button', { name })).toBeNull()
})

it('sends the report only after the question, and says why it was refused', async () => {
  service.sendReport.mockRejectedValueOnce({ response: { status: 409, data: { detail: 'The patient has no phone number' } } })
  show(verified)
  fireEvent.click(await screen.findByRole('button', { name: 'Send to patient' }))
  expect(service.sendReport).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Send report' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('The patient has no phone number')
  service.sendReport.mockResolvedValue({ status: 'queued', version: 1 })
  fireEvent.click(screen.getByRole('button', { name: 'Send report' }))
  expect(await screen.findByRole('status')).toHaveTextContent('on its way')
})

it('corrects results with all values and a reason', async () => {
  service.correctResults.mockResolvedValue(waiting)
  show(verified)
  fireEvent.click(await screen.findByRole('button', { name: 'Correct results' }))
  const dialog = within(screen.getByRole('dialog'))
  const save = dialog.getByRole('button', { name: 'Save correction' })
  fireEvent.change(dialog.getByLabelText('HB, now 11'), { target: { value: '14 ' } })
  expect(save).toBeDisabled()
  fireEvent.change(dialog.getByLabelText(/^Why is it corrected/), { target: { value: 'Wrong tube' } })
  fireEvent.click(save)
  await waitFor(() => expect(service.correctResults).toHaveBeenCalledWith('order-1', { results: { HB: '14' }, notes: 'Clear', reason: 'Wrong tube' }))
})

it('shows what a waiting correction changes, and asks to confirm a critical value', async () => {
  const critical = [{ key: 'K', test_name: 'Potassium', value: '7', direction: 'high', limit: 6.5 }]
  service.verifyCorrection.mockRejectedValueOnce({ response: { status: 409, data: { detail: { code: 'CRITICAL_CONFIRMATION_REQUIRED', critical } } } })
  show(waiting)
  expect(await screen.findByText('HB: 11 becomes 14')).toBeInTheDocument()
  expect(screen.getByText('K: nothing becomes 4')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Correct results' })).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Verify correction' }))
  service.verifyCorrection.mockResolvedValue(verified)
  fireEvent.click(await screen.findByRole('button', { name: 'Values are correct, verify' }))
  await waitFor(() => expect(service.verifyCorrection).toHaveBeenLastCalledWith('order-1', true))
  expect(service.verifyResults).not.toHaveBeenCalled()
})

it('withdraws a correction', async () => {
  service.withdrawCorrection.mockResolvedValue(verified)
  show(waiting)
  fireEvent.click(await screen.findByRole('button', { name: 'Withdraw' }))
  await waitFor(() => expect(service.withdrawCorrection).toHaveBeenCalledWith('order-1'))
})

it('finds an order by its label, and goes back to all orders', async () => {
  show(verified)
  const box = await screen.findByRole('textbox', { name: /^Scan a label/ })
  fireEvent.change(box, { target: { value: ' S-000012 ' } })
  service.listOrders.mockResolvedValue([{ ...verified, status: 'completed' }])
  fireEvent.submit(screen.getByRole('search'))
  await waitFor(() => expect(service.listOrders).toHaveBeenLastCalledWith(expect.objectContaining({ search: 'S-000012', page: 1 })))
  service.listOrders.mockResolvedValue([])
  fireEvent.click(await screen.findByRole('button', { name: 'Show all orders' }))
  await waitFor(() => expect(service.listOrders.mock.lastCall![0]).not.toHaveProperty('search'))
  expect(box).toHaveValue('')
})
